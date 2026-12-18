"""HTTP client for the domain service.

The acting identity is asserted by trusted server code (X-Acting-User,
X-Namespace) and authenticated with the service token; tool arguments never
reach these headers. Reads are retried on 5xx/timeouts/connection errors;
writes are retried only with the same Idempotency-Key, and a write whose
response was lost is reported as `outcome_unknown` if retries run out.
"""
from __future__ import annotations

import asyncio
import os
import random
import time

import httpx

from nimbus.common import Principal


class DomainError(Exception):
    def __init__(self, status: int, code: str, retryable: bool = False, attempts: int = 1):
        super().__init__(f"{status} {code}")
        self.status, self.code, self.retryable, self.attempts = status, code, retryable, attempts


class DomainOutcomeUnknown(DomainError):
    """A write may have been applied but the response was lost."""


RETRYABLE_EXC = (httpx.TimeoutException, httpx.TransportError, httpx.RemoteProtocolError)


class DomainClient:
    def __init__(self, base_url: str | None = None, service_token: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url or os.environ.get("DOMAIN_API_URL", "http://domain-api:8100")
        self.token = service_token or os.environ.get("DOMAIN_SERVICE_TOKEN", "")
        self.client = httpx.AsyncClient(base_url=self.base_url, transport=transport,
                                        limits=httpx.Limits(max_connections=50, max_keepalive_connections=10))

    async def close(self) -> None:
        await self.client.aclose()

    def _headers(self, p: Principal) -> dict:
        return {"Authorization": f"Bearer {self.token}", "X-Acting-User": p.user_id, "X-Namespace": p.namespace}

    async def health(self) -> dict:
        r = await self.client.get("/health", timeout=3)
        return r.json()

    async def _request(self, method: str, path: str, p: Principal, *, timeout: float, retries: int,
                       deadline: float | None, write: bool, json_body=None, idem_key: str | None = None) -> tuple[dict, int, bool]:
        headers = self._headers(p)
        if idem_key:
            headers["Idempotency-Key"] = idem_key
        attempt, last_exc = 0, None
        while True:
            attempt += 1
            remaining = (deadline - time.monotonic()) if deadline else timeout
            if remaining <= 0.05:
                break
            try:
                r = await self.client.request(method, path, headers=headers, json=json_body,
                                              timeout=min(timeout, remaining))
            except RETRYABLE_EXC as exc:
                last_exc = exc
            else:
                if r.status_code < 500:
                    if r.status_code >= 400:
                        code = (r.json().get("error") or {}).get("code", f"http_{r.status_code}")
                        raise DomainError(r.status_code, code, attempts=attempt)
                    return r.json(), attempt, r.headers.get("idempotent-replayed") == "true"
                last_exc = DomainError(r.status_code, f"http_{r.status_code}", retryable=True, attempts=attempt)
            if attempt > retries:
                break
            await asyncio.sleep(min(2.0, 0.2 * 2 ** (attempt - 1)) * (0.5 + random.random() / 2))
        if write:
            raise DomainOutcomeUnknown(0, f"outcome_unknown:{type(last_exc).__name__}", retryable=True, attempts=attempt)
        if isinstance(last_exc, DomainError):
            last_exc.attempts = attempt
            raise last_exc
        raise DomainError(0, f"unavailable:{type(last_exc).__name__ if last_exc else 'deadline'}", retryable=True,
                          attempts=attempt)

    async def get_account(self, p: Principal, *, timeout=5.0, retries=2, deadline=None):
        return await self._request("GET", "/v1/account", p, timeout=timeout, retries=retries, deadline=deadline,
                                   write=False)

    async def get_service_status(self, p: Principal, service_id: str, *, timeout=5.0, retries=2, deadline=None):
        return await self._request("GET", f"/v1/services/{service_id}/status", p, timeout=timeout, retries=retries,
                                   deadline=deadline, write=False)

    async def get_ticket(self, p: Principal, ticket_id: str, *, timeout=5.0, retries=2, deadline=None):
        return await self._request("GET", f"/v1/tickets/{ticket_id}", p, timeout=timeout, retries=retries,
                                   deadline=deadline, write=False)

    async def create_ticket(self, p: Principal, body: dict, idem_key: str, *, timeout=5.0, retries=2, deadline=None):
        return await self._request("POST", "/v1/tickets", p, timeout=timeout, retries=retries, deadline=deadline,
                                   write=True, json_body=body, idem_key=idem_key)
