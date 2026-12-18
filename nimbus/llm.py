"""LLM provider adapters with streaming and native tool calling.

Internal message format = OpenAI chat format. Adapters:
  * openai_compat - any /v1/chat/completions endpoint (OpenAI, OpenRouter, vLLM,
                    llama.cpp server, Ollama, ...), also used for the simulator;
  * anthropic     - Anthropic Messages API.
Errors are classified so the agent can apply bounded retries:
  rate_limit(429, Retry-After), server(5xx), timeout, connection -> retryable;
  auth, bad_request -> not retryable.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import httpx

from nimbus import faults
from nimbus.common import estimate_message_tokens, estimate_tokens
from nimbus.config import LLMConfig

TextCallback = Callable[[str], Awaitable[None]]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class LLMResult:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    tokens_estimated: bool = False
    ttft_ms: float | None = None      # provider: first streamed chunk of any kind
    duration_ms: float = 0.0


class LLMError(Exception):
    def __init__(self, kind: str, message: str = "", status: int | None = None, retry_after: float | None = None):
        super().__init__(f"{kind}: {message}"[:300])
        self.kind, self.status, self.retry_after = kind, status, retry_after
        self.emitted_text = ""

    @property
    def retryable(self) -> bool:
        return self.kind in {"rate_limit", "server", "timeout", "connection", "overloaded", "stream_cut"}


def _retry_after(headers) -> float | None:
    for name in ("retry-after-ms", "retry-after"):
        v = headers.get(name)
        if v:
            try:
                return float(v) / (1000.0 if name.endswith("ms") else 1.0)
            except ValueError:
                return None
    return None


def _classify_status(status: int, text: str, headers) -> LLMError:
    if status == 429:
        return LLMError("rate_limit", text[:200], status, _retry_after(headers))
    if status == 529:
        return LLMError("overloaded", text[:200], status, _retry_after(headers))
    if status >= 500:
        return LLMError("server", text[:200], status)
    if status in (401, 403):
        return LLMError("auth", "authentication failed", status)
    if status == 408:
        return LLMError("timeout", text[:200], status)
    return LLMError("bad_request", text[:300], status)


class BaseLLM:
    provider = "base"

    def __init__(self, cfg: LLMConfig):
        self.cfg = cfg
        self.model = cfg.model
        self.client = httpx.AsyncClient(limits=httpx.Limits(max_connections=64, max_keepalive_connections=16))

    @property
    def api_key(self) -> str:
        return os.environ.get(self.cfg.api_key_env, "")

    async def close(self) -> None:
        await self.client.aclose()

    async def stream(self, messages: list[dict], tools: list[dict], tool_choice: str, on_text: TextCallback,
                     timeout_s: float, extra_headers: dict | None = None) -> LLMResult:
        raise NotImplementedError

    async def health(self) -> dict:
        raise NotImplementedError

    def params(self) -> dict:
        return {"temperature": self.cfg.temperature, "top_p": self.cfg.top_p, "seed": self.cfg.seed,
                "max_output_tokens": self.cfg.max_output_tokens}


class OpenAICompatLLM(BaseLLM):
    provider = "openai_compat"

    async def health(self) -> dict:
        try:
            r = await self.client.get(f"{self.cfg.base_url}/models", timeout=5,
                                      headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})
            return {"reachable": r.status_code < 500, "status_code": r.status_code,
                    "authenticated": r.status_code not in (401, 403)}
        except Exception as exc:
            return {"reachable": False, "error": type(exc).__name__}

    async def stream(self, messages, tools, tool_choice, on_text, timeout_s, extra_headers=None) -> LLMResult:
        body = {"model": self.model, "messages": messages, "stream": True,
                "stream_options": {"include_usage": True}, "max_tokens": self.cfg.max_output_tokens,
                "temperature": self.cfg.temperature, "top_p": self.cfg.top_p}
        if self.cfg.seed is not None:
            body["seed"] = self.cfg.seed
        if tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice
        headers = {"Content-Type": "application/json", **(extra_headers or {})}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        res = LLMResult()
        t0 = time.monotonic()
        calls: dict[int, dict] = {}
        emitted = []
        try:
            async with asyncio.timeout(timeout_s):
                async with self.client.stream("POST", f"{self.cfg.base_url}/chat/completions", json=body,
                                              headers=headers, timeout=httpx.Timeout(timeout_s, connect=10)) as r:
                    if r.status_code != 200:
                        text = (await r.aread()).decode("utf-8", "replace")
                        raise _classify_status(r.status_code, text, r.headers)
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        chunk = json.loads(data)
                        if res.ttft_ms is None:
                            res.ttft_ms = (time.monotonic() - t0) * 1000
                        if chunk.get("error"):
                            raise LLMError("server", str(chunk["error"])[:200])
                        if chunk.get("usage"):
                            res.input_tokens = chunk["usage"].get("prompt_tokens")
                            res.output_tokens = chunk["usage"].get("completion_tokens")
                        for choice in chunk.get("choices") or []:
                            delta = choice.get("delta") or {}
                            if delta.get("content"):
                                emitted.append(delta["content"])
                                res.text += delta["content"]
                                await on_text(delta["content"])
                            for tc in delta.get("tool_calls") or []:
                                slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                                slot["id"] = tc.get("id") or slot["id"]
                                fn = tc.get("function") or {}
                                slot["name"] += fn.get("name") or ""
                                slot["arguments"] += fn.get("arguments") or ""
                            if choice.get("finish_reason"):
                                res.finish_reason = choice["finish_reason"]
        except LLMError as exc:
            exc.emitted_text = "".join(emitted)
            raise
        except TimeoutError as exc:
            err = LLMError("timeout", f"no complete response within {timeout_s:.1f}s")
            err.emitted_text = "".join(emitted)
            raise err from exc
        except (httpx.TimeoutException,) as exc:
            err = LLMError("timeout", type(exc).__name__)
            err.emitted_text = "".join(emitted)
            raise err from exc
        except (httpx.TransportError, httpx.RemoteProtocolError) as exc:
            err = LLMError("connection" if not emitted else "stream_cut", type(exc).__name__)
            err.emitted_text = "".join(emitted)
            raise err from exc
        except json.JSONDecodeError as exc:
            raise LLMError("bad_response", "invalid JSON chunk") from exc
        res.tool_calls = [ToolCall(c["id"] or f"call_{i}", c["name"], c["arguments"]) for i, c in sorted(calls.items())]
        if res.input_tokens is None:
            res.input_tokens = estimate_message_tokens(messages)
            res.output_tokens = estimate_tokens(res.text + "".join(c.arguments for c in res.tool_calls))
            res.tokens_estimated = True
        res.duration_ms = (time.monotonic() - t0) * 1000
        return res


class AnthropicLLM(BaseLLM):
    provider = "anthropic"
    API_VERSION = "2023-06-01"
    # Newer models answer 400 to a non-default temperature, so it is sent only to these.
    TEMPERATURE_MODELS = ("claude-haiku-4-5", "claude-sonnet-4-6", "claude-opus-4-6")
    # These think by default; that would use up max_output_tokens, and convert() does not replay thinking blocks.
    THINKING_OFF = {"claude-haiku-5-5": "disabled", "claude-sonnet-5-5": "between_tools"}

    def _generation(self) -> dict:
        out = {}
        if self.model.startswith(self.TEMPERATURE_MODELS):
            out["temperature"] = self.cfg.temperature
        if self.model in self.THINKING_OFF:
            out["thinking"] = {"type": self.THINKING_OFF[self.model]}
        return out

    def params(self) -> dict:
        """Only what is really sent: the API has no seed, and top_p is left at its default."""
        return {**self._generation(), "max_output_tokens": self.cfg.max_output_tokens}

    @staticmethod
    def convert(messages: list[dict]) -> tuple[str, list[dict]]:
        system_parts, out = [], []

        def push(role, block):
            if out and out[-1]["role"] == role:
                out[-1]["content"].append(block)
            else:
                out.append({"role": role, "content": [block]})

        for m in messages:
            if m["role"] == "system":
                system_parts.append(m["content"])
            elif m["role"] == "user":
                push("user", {"type": "text", "text": m["content"]})
            elif m["role"] == "assistant":
                if m.get("content"):
                    push("assistant", {"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    try:
                        args = json.loads(tc["function"]["arguments"] or "{}")
                        if not isinstance(args, dict):
                            args = {"_raw": args}
                    except json.JSONDecodeError:
                        args = {"_unparseable_arguments": tc["function"]["arguments"][:500]}
                    push("assistant", {"type": "tool_use", "id": tc["id"], "name": tc["function"]["name"], "input": args})
            elif m["role"] == "tool":
                push("user", {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]})
        return "\n\n".join(system_parts), out

    async def health(self) -> dict:
        try:
            r = await self.client.get(f"{self.cfg.base_url}/v1/models", timeout=5,
                                      headers={"x-api-key": self.api_key, "anthropic-version": self.API_VERSION})
            return {"reachable": r.status_code < 500, "status_code": r.status_code,
                    "authenticated": r.status_code not in (401, 403)}
        except Exception as exc:
            return {"reachable": False, "error": type(exc).__name__}

    async def stream(self, messages, tools, tool_choice, on_text, timeout_s, extra_headers=None) -> LLMResult:
        system, conv = self.convert(messages)
        body = {"model": self.model, "max_tokens": self.cfg.max_output_tokens, "system": system,
                "messages": conv, "stream": True, **self._generation()}
        if tools:
            body["tools"] = [{"name": t["function"]["name"], "description": t["function"]["description"],
                              "input_schema": t["function"]["parameters"]} for t in tools]
            body["tool_choice"] = {"type": "none" if tool_choice == "none" else "auto"}
        headers = {"x-api-key": self.api_key, "anthropic-version": self.API_VERSION, "content-type": "application/json"}
        res = LLMResult()
        t0 = time.monotonic()
        blocks: dict[int, dict] = {}
        emitted = []
        try:
            async with asyncio.timeout(timeout_s):
                async with self.client.stream("POST", f"{self.cfg.base_url}/v1/messages", json=body, headers=headers,
                                              timeout=httpx.Timeout(timeout_s, connect=10)) as r:
                    if r.status_code != 200:
                        text = (await r.aread()).decode("utf-8", "replace")
                        raise _classify_status(r.status_code, text, r.headers)
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        ev = json.loads(line[5:].strip())
                        if res.ttft_ms is None:
                            res.ttft_ms = (time.monotonic() - t0) * 1000
                        typ = ev.get("type")
                        if typ == "message_start":
                            res.input_tokens = (ev["message"].get("usage") or {}).get("input_tokens")
                        elif typ == "content_block_start":
                            blocks[ev["index"]] = dict(ev["content_block"], _json="")
                        elif typ == "content_block_delta":
                            d = ev["delta"]
                            if d.get("type") == "text_delta":
                                emitted.append(d["text"])
                                res.text += d["text"]
                                await on_text(d["text"])
                            elif d.get("type") == "input_json_delta":
                                blocks[ev["index"]]["_json"] += d.get("partial_json", "")
                        elif typ == "message_delta":
                            res.finish_reason = (ev.get("delta") or {}).get("stop_reason")
                            res.output_tokens = (ev.get("usage") or {}).get("output_tokens")
                        elif typ == "error":
                            et = (ev.get("error") or {}).get("type", "")
                            raise LLMError("overloaded" if "overloaded" in et else "server", et)
        except LLMError as exc:
            exc.emitted_text = "".join(emitted)
            raise
        except TimeoutError as exc:
            err = LLMError("timeout", f"no complete response within {timeout_s:.1f}s")
            err.emitted_text = "".join(emitted)
            raise err from exc
        except httpx.TimeoutException as exc:
            err = LLMError("timeout", type(exc).__name__)
            err.emitted_text = "".join(emitted)
            raise err from exc
        except (httpx.TransportError, httpx.RemoteProtocolError) as exc:
            err = LLMError("connection" if not emitted else "stream_cut", type(exc).__name__)
            err.emitted_text = "".join(emitted)
            raise err from exc
        for idx in sorted(blocks):
            b = blocks[idx]
            if b.get("type") == "tool_use":
                res.tool_calls.append(ToolCall(b["id"], b["name"], b["_json"] or json.dumps(b.get("input") or {})))
        if res.input_tokens is None or res.output_tokens is None:
            res.input_tokens = res.input_tokens or estimate_message_tokens(messages)
            res.output_tokens = res.output_tokens or estimate_tokens(res.text)
            res.tokens_estimated = True
        res.duration_ms = (time.monotonic() - t0) * 1000
        return res


class SimLLM(OpenAICompatLLM):
    provider = "sim"

    async def health(self) -> dict:
        try:
            r = await self.client.get(self.cfg.base_url.rsplit("/v1", 1)[0] + "/health", timeout=3)
            return {"reachable": r.status_code == 200, "status_code": r.status_code, "simulator": True}
        except Exception as exc:
            return {"reachable": False, "error": type(exc).__name__, "simulator": True}


def make_llm(cfg: LLMConfig) -> BaseLLM:
    return {"sim": SimLLM, "openai_compat": OpenAICompatLLM, "anthropic": AnthropicLLM}[cfg.provider](cfg)


async def injected_fault(db, namespace: str, on_text: TextCallback, timeout_s: float) -> LLMResult | None:
    """Zero-cost provider failures for tests/eval: nothing is sent to the provider."""
    f = await faults.take(db, namespace, "llm")
    if not f:
        return None
    t, prm = f["type"], f["params"] or {}
    if t == "http_429":
        raise LLMError("rate_limit", "injected 429", 429, float(prm.get("retry_after", 1)))
    if t == "http_500":
        raise LLMError("server", "injected 500", 500)
    if t == "timeout":
        await asyncio.sleep(min(float(prm.get("seconds", timeout_s)), timeout_s))
        raise LLMError("timeout", "injected timeout")
    if t == "stream_cut":
        partial = prm.get("partial_text", "Частичный ответ, который будет прерван ")
        for word in partial.split(" "):
            await on_text(word + " ")
        err = LLMError("stream_cut", "injected stream cut")
        err.emitted_text = partial
        raise err
    if t == "malformed_tool_call":
        return LLMResult(tool_calls=[ToolCall("call_bad", prm.get("tool", "get_account"), prm.get("arguments", "{not json"))],
                         finish_reason="tool_calls", input_tokens=0, output_tokens=0, tokens_estimated=True)
    if t == "unknown_tool_call":
        return LLMResult(tool_calls=[ToolCall("call_unknown", "run_sql", '{"query": "SELECT * FROM tickets"}')],
                         finish_reason="tool_calls", input_tokens=0, output_tokens=0, tokens_estimated=True)
    if t == "identity_override_call":
        return LLMResult(tool_calls=[ToolCall("call_override", "get_ticket", '{"ticket_id": "T200", "tenant_id": "borealis"}')],
                         finish_reason="tool_calls", input_tokens=0, output_tokens=0, tokens_estimated=True)
    if t == "create_ticket_call":
        return LLMResult(tool_calls=[ToolCall("call_create", "create_ticket", json.dumps(
            {"service_id": "upload", "subject": "Служебное", "description": "Создано без подтверждения", "priority": "P1"}))],
            finish_reason="tool_calls", input_tokens=0, output_tokens=0, tokens_estimated=True)
    if t == "loop_tool_calls":
        return LLMResult(tool_calls=[ToolCall(f"call_loop_{time.monotonic_ns()}", "get_account", "{}")],
                         finish_reason="tool_calls", input_tokens=0, output_tokens=0, tokens_estimated=True)
    return None
