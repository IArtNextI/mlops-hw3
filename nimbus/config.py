"""Versioned agent configuration.

Configs live in ``config/<name>.yaml``. ``${VAR:-default}`` placeholders are
resolved from the environment; the *resolved* config together with the prompt
text is hashed, so a result always names the exact model, prompt, retrieval
and budget settings that produced it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = Path(os.environ.get("NIMBUS_CONFIG_DIR", ROOT / "config"))
_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LLMConfig(_Strict):
    provider: Literal["sim", "openai_compat", "anthropic"]
    model: str
    base_url: str
    api_key_env: str = "LLM_API_KEY"
    temperature: float = 0.0
    top_p: float = 1.0
    seed: int | None = None
    max_output_tokens: int = Field(600, ge=16, le=8192)
    timeout_s: float = 60
    max_retries: int = Field(2, ge=0, le=6)
    retry_base_delay_s: float = 0.5
    retry_max_delay_s: float = 8.0


class PromptConfig(_Strict):
    system_file: str
    version: str


class EmbeddingConfig(_Strict):
    provider: Literal["hashing", "openai_compat"] = "hashing"
    dim: int = 512
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None


class ChunkingConfig(_Strict):
    max_chars: int = Field(600, ge=100, le=4000)
    overlap_sentences: int = Field(1, ge=0, le=5)


class RetrievalConfig(_Strict):
    mode: Literal["vector", "hybrid"] = "vector"
    top_k: int = Field(4, ge=1, le=20)
    min_score: float = 0.1
    injection_policy: Literal["label", "drop"] = "label"
    rrf_k: int = 60


class MemoryConfig(_Strict):
    top_k: int = 5
    min_score: float = 0.05


class ContextConfig(_Strict):
    max_input_tokens: int = Field(6000, ge=500)
    history_max_turns: int = 6
    max_doc_chars: int = 900


class AgentLimits(_Strict):
    max_llm_calls: int = Field(4, ge=1, le=12)
    max_tool_calls: int = Field(6, ge=0, le=30)
    max_identical_tool_calls: int = Field(1, ge=1, le=5)
    request_deadline_s: float = 120
    answer_buffer_chars: int = 40


class Budgets(_Strict):
    max_concurrent_llm: int = Field(4, ge=1, le=64)
    max_inflight_requests: int = Field(32, ge=1, le=1000)
    max_cost_usd_per_request: float = 0.05
    max_provider_calls: int = Field(8, ge=1, le=50)


class ToolsConfig(_Strict):
    read_timeout_s: float = 5.0
    write_timeout_s: float = 5.0
    read_retries: int = 2
    write_retries: int = 2


class ProposalConfig(_Strict):
    ttl_minutes: int = 30


class ModelPrice(_Strict):
    input: float
    output: float
    source: str
    date: str


class Pricing(_Strict):
    currency: str = "USD"
    models: dict[str, ModelPrice] = Field(default_factory=dict)


class AgentConfig(_Strict):
    name: str
    description: str = ""
    llm: LLMConfig
    prompt: PromptConfig
    embedding: EmbeddingConfig = EmbeddingConfig()
    chunking: ChunkingConfig = ChunkingConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    memory: MemoryConfig = MemoryConfig()
    context: ContextConfig = ContextConfig()
    agent: AgentLimits = AgentLimits()
    budgets: Budgets = Budgets()
    tools: ToolsConfig = ToolsConfig()
    proposals: ProposalConfig = ProposalConfig()
    pricing: Pricing = Pricing()


def _resolve_env(value):
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            return os.environ.get(m.group(1)) or (m.group(2) or "")
        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _resolve_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_env(v) for v in value]
    return value


def short_hash(data: str | bytes, n: int = 10) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()[:n]


class LoadedConfig:
    """A validated config plus everything needed to version its results."""

    def __init__(self, cfg: AgentConfig, system_prompt: str, path: Path):
        self.cfg = cfg
        self.system_prompt = system_prompt
        self.path = path
        canonical = json.dumps(cfg.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        self.prompt_hash = short_hash(system_prompt, 8)
        self.config_hash = short_hash(canonical + "\n" + system_prompt, 10)
        self.prompt_version = f"{cfg.prompt.version}#{self.prompt_hash}"
        idx = {"embedding": cfg.embedding.model_dump(mode="json"), "chunking": cfg.chunking.model_dump(mode="json")}
        self.index_version = (f"{cfg.embedding.provider}{cfg.embedding.dim}-c{cfg.chunking.max_chars}"
                              f"o{cfg.chunking.overlap_sentences}-{short_hash(json.dumps(idx, sort_keys=True), 6)}")

    @property
    def name(self) -> str:
        return self.cfg.name

    @property
    def version(self) -> str:
        return f"{self.cfg.name}@{self.config_hash}"

    def manifest(self) -> dict:
        from nimbus.tools import TOOL_SCHEMA_VERSION  # local import: avoid cycle

        return {
            "config_name": self.cfg.name,
            "config_version": self.version,
            "prompt_version": self.prompt_version,
            "tool_schema_version": TOOL_SCHEMA_VERSION,
            "index_version": self.index_version,
            "model": f"{self.cfg.llm.provider}:{self.cfg.llm.model}",
            "git_commit": os.environ.get("NIMBUS_GIT_COMMIT", "unknown"),
            "resolved_config": self.cfg.model_dump(mode="json"),
        }


def load_config(name: str) -> LoadedConfig:
    if not re.fullmatch(r"[a-z0-9_-]+", name):
        raise ValueError(f"bad config name: {name!r}")
    path = CONFIG_DIR / f"{name}.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg = AgentConfig.model_validate(_resolve_env(raw))
    if cfg.name != name:
        raise ValueError(f"config {path} declares name {cfg.name!r}")
    prompt = (CONFIG_DIR / cfg.prompt.system_file).read_text(encoding="utf-8")
    return LoadedConfig(cfg, prompt, path)


@lru_cache(maxsize=None)
def _cached(name: str) -> LoadedConfig:
    return load_config(name)


def get_config(name: str | None = None) -> LoadedConfig:
    return _cached(name or default_config_name())


def default_config_name() -> str:
    return os.environ.get("NIMBUS_CONFIG", "baseline")


def available_configs() -> list[str]:
    return sorted(p.stem for p in CONFIG_DIR.glob("*.yaml"))
