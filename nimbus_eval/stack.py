"""Self-contained local stack (domain API + LLM simulator + agent API as
uvicorn subprocesses over dedicated test databases). Used by the pytest suite
and by the pre-release check; never touches the main instance's data."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psycopg
import yaml

ROOT = Path(__file__).resolve().parents[1]
TEST_DB = os.environ.get("TEST_DB_URL", "postgresql://nimbus:nimbus@localhost:5432/nimbus_test")
TEST_DOMAIN_DB = os.environ.get("TEST_DOMAIN_DB_URL", "postgresql://nimbus:nimbus@localhost:5432/domain_test")
TEST_VEC_DB = os.environ.get("TEST_VECTOR_DB_URL", "postgresql://vectors:vectors@localhost:5433/vectors_test")
TOKENS = {u: f"ntk_test_{u}_0123456789" for u in ("alice", "anton", "olga", "boris")}
ADMIN = "test-admin-token"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def reset_db(url: str, vector: bool = False) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public")
        if vector:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")


class Proc:
    def __init__(self, name: str, module: str, port: int, env: dict, log_dir: Path):
        self.name, self.module, self.port, self.env = name, module, port, env
        self.log = open(log_dir / f"{name}.log", "ab")
        self.p: subprocess.Popen | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, health: str = "/health", timeout: float = 60) -> None:
        self.p = subprocess.Popen([sys.executable, "-m", "uvicorn", self.module, "--host", "127.0.0.1",
                                   "--port", str(self.port), "--no-access-log"], cwd=ROOT, env=self.env,
                                  stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.p.poll() is not None:
                raise RuntimeError(f"{self.name} exited early, see its log")
            try:
                if httpx.get(self.url + health, timeout=1).status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        raise RuntimeError(f"{self.name} did not become healthy")

    def stop(self) -> None:
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(10)
            except subprocess.TimeoutExpired:
                self.p.kill()

    def ensure_running(self) -> None:
        """The app exits on /admin/restart (in Docker the restart policy restarts it)."""
        if self.p is None or self.p.poll() is not None:
            self.start("/health/live")


def write_test_configs(dst: Path) -> None:
    shutil.copytree(ROOT / "config", dst, dirs_exist_ok=True)
    base = yaml.safe_load((ROOT / "config" / "baseline.yaml").read_text("utf-8"))
    tight = dict(base, name="tight", description="test-only: small limits for limit/timeout tests")
    tight["llm"] = dict(base["llm"], timeout_s=2.0, max_retries=1, retry_base_delay_s=0.1)
    tight["agent"] = dict(base["agent"], max_llm_calls=3, request_deadline_s=6)
    (dst / "tight.yaml").write_text(yaml.safe_dump(tight, allow_unicode=True), "utf-8")
    tiny = dict(base, name="tinyctx", description="test-only: input budget smaller than the mandatory context")
    tiny["context"] = dict(base["context"], max_input_tokens=600)
    (dst / "tinyctx.yaml").write_text(yaml.safe_dump(tiny, allow_unicode=True), "utf-8")
    costly = dict(base, name="costly", description="test-only: priced simulator so the cost budget triggers")
    costly["pricing"] = {"currency": "USD", "models": {"nimbus-sim-1": {"input": 1000.0, "output": 1000.0,
                                                                        "source": "test", "date": "2026-12-12"}}}
    (dst / "costly.yaml").write_text(yaml.safe_dump(costly, allow_unicode=True), "utf-8")
    few = dict(base, name="fewcalls", description="test-only: provider call cap below steps x retries")
    few["budgets"] = dict(base["budgets"], max_provider_calls=2)
    (dst / "fewcalls.yaml").write_text(yaml.safe_dump(few, allow_unicode=True), "utf-8")


class LocalStack:
    """Start domain/sim/app subprocesses; supervises app restarts like Docker's restart policy."""

    def __init__(self, config: str = "baseline"):
        reset_db(TEST_DB)
        reset_db(TEST_DOMAIN_DB)
        reset_db(TEST_VEC_DB, vector=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="nimbus-stack-"))
        cfg_dir = self.tmp / "config"
        write_test_configs(cfg_dir)
        ports = {k: free_port() for k in ("app", "domain", "sim")}
        env = {**os.environ,
               "NIMBUS_DB_URL": TEST_DB, "NIMBUS_VECTOR_DB_URL": TEST_VEC_DB, "DOMAIN_DB_URL": TEST_DOMAIN_DB,
               "DOMAIN_API_URL": f"http://127.0.0.1:{ports['domain']}", "DOMAIN_SERVICE_TOKEN": "test-service-token",
               "DOMAIN_ADMIN_TOKEN": "test-domain-admin", "DOMAIN_FAULTS_ENABLED": "true",
               "DOMAIN_STATE_FILE": str(ROOT / "data" / "service_state.json"), "NIMBUS_ADMIN_TOKEN": ADMIN,
               "NIMBUS_FAULTS_ENABLED": "true", "NIMBUS_CONFIG": config, "NIMBUS_CONFIG_DIR": str(cfg_dir),
               "LLM_PROVIDER": "sim", "LLM_MODEL": "nimbus-sim-1", "LLM_BASE_URL": f"http://127.0.0.1:{ports['sim']}/v1",
               "LLM_API_KEY": "", "SIM_TTFT_MS": "30", "SIM_CHUNK_MS": "2", "PHOENIX_COLLECTOR_ENDPOINT": "",
               **{f"NIMBUS_TOKEN_{u.upper()}": t for u, t in TOKENS.items()}}
        for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
            env.pop(k, None)
        self.env = env
        self.domain = Proc("domain", "domain_api.main:app", ports["domain"], env, self.tmp)
        self.sim = Proc("sim", "llm_sim.main:app", ports["sim"], env, self.tmp)
        self.app = Proc("app", "nimbus.api:app", ports["app"], env, self.tmp)
        self.domain.start()
        self.sim.start()
        seed = subprocess.run([sys.executable, "-m", "nimbus.seed"], cwd=ROOT, env=env, capture_output=True, text=True)
        if seed.returncode != 0:
            raise RuntimeError(seed.stdout + seed.stderr)
        self.seed_output = seed.stdout
        self.app.start("/health/live")
        self._stop = False
        import threading

        def supervise():
            while not self._stop:
                time.sleep(0.3)
                if self.app.p and self.app.p.poll() is not None and not self._stop:
                    try:
                        self.app.start("/health/live")
                    except Exception:
                        pass
        threading.Thread(target=supervise, daemon=True).start()

    def stop(self) -> None:
        self._stop = True
        for p in (self.app, self.sim, self.domain):
            p.stop()
