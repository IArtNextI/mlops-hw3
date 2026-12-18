"""Test stack: real PostgreSQL + pgvector (dedicated *_test databases, wiped at
session start), the domain service, the LLM simulator and the agent API, each
started as a uvicorn subprocess (nimbus_eval/stack.py). No paid LLM calls are
possible: the app is pointed at the simulator."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx
import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nimbus_eval.client import Client  # noqa: E402
from nimbus_eval.stack import ADMIN, TEST_DB, TEST_DOMAIN_DB, TEST_VEC_DB, TOKENS, LocalStack  # noqa: E402,F401


class Stack:
    def __init__(self, ls: LocalStack):
        self.ls = ls
        self.app, self.domain, self.sim, self.env = ls.app, ls.domain, ls.sim, ls.env
        self.seed_output = ls.seed_output

    def client(self, token: str | None = None) -> Client:
        return Client(self.app.url, token, ADMIN, timeout=60)

    def namespace(self, config: str | None = None, overrides: dict | None = None) -> tuple[Client, dict]:
        c = self.client()
        return c, c.create_namespace(config=config, overrides=overrides)

    def sim_fault(self, namespace: str, type_: str, count: int = 1, params: dict | None = None) -> None:
        httpx.post(self.sim.url + "/admin/faults", json={"namespace": namespace, "type": type_, "count": count,
                                                          "params": params or {}}).raise_for_status()

    def restart_app(self) -> tuple[str, str]:
        c = self.client()
        before = c.health()["boot_id"]
        try:
            httpx.post(self.app.url + "/admin/restart", headers={"X-Admin-Token": ADMIN}, timeout=5)
        except httpx.HTTPError:
            pass
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                after = httpx.get(self.app.url + "/health/live", timeout=1).json()["boot_id"]
                if after != before:
                    return before, after
            except (httpx.HTTPError, ValueError, KeyError):
                pass
            time.sleep(0.2)
        raise RuntimeError("app did not restart")

    def sql(self, query: str, params=()) -> list[tuple]:
        with psycopg.connect(TEST_DB) as conn:
            return conn.execute(query, params).fetchall()

    def vsql_exec(self, query: str, params=()) -> None:
        with psycopg.connect(TEST_VEC_DB) as conn:
            conn.execute(query, params)

    def vsql(self, query: str, params=()) -> list[tuple]:
        with psycopg.connect(TEST_VEC_DB) as conn:
            return conn.execute(query, params).fetchall()


@pytest.fixture(scope="session")
def stack():
    ls = LocalStack("baseline")
    yield Stack(ls)
    ls.stop()


@pytest.fixture()
def ns(stack):
    """A fresh isolated namespace (own copy of the initial domain state, own tokens)."""
    c, info = stack.namespace()
    yield c, info
    c.close()
