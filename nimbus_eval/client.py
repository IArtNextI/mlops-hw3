"""HTTP/SSE client used by the evaluation runner, load generator and tests.

Client-side timing: `ttft_ms` is measured from sending the request to the first
`delta` event with non-empty text (service events such as `status` or
`request` never count); `duration_ms` until the `done` event.
"""
from __future__ import annotations

import json
import time
import uuid

import httpx


class Client:
    def __init__(self, base_url: str, token: str | None = None, admin_token: str | None = None, timeout: float = 180):
        self.base_url = base_url.rstrip("/")
        self.token, self.admin_token = token, admin_token
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout)

    def close(self):
        self.http.close()

    def _h(self, token: str | None = None) -> dict:
        return {"Authorization": f"Bearer {token or self.token}"}

    def _admin(self) -> dict:
        return {"X-Admin-Token": self.admin_token or ""}

    # ---------------------------------------------------------------- user API
    def me(self, token=None):
        return self.http.get("/v1/me", headers=self._h(token))

    def new_dialog(self, token=None) -> str:
        r = self.http.post("/v1/dialogs", json={}, headers=self._h(token))
        r.raise_for_status()
        return r.json()["dialog_id"]

    def send(self, dialog_id: str, text: str, token=None, idempotency_key: str | None = None,
             stop_after_first_delta: bool = False) -> dict:
        body = {"text": text}
        if idempotency_key:
            body["idempotency_key"] = idempotency_key
        out = {"events": [], "answer": "", "status": None, "http_status": None, "request_id": None,
               "ttft_ms": None, "duration_ms": None, "proposals": [], "done": None, "resets": 0}
        t0 = time.monotonic()
        with self.http.stream("POST", f"/v1/dialogs/{dialog_id}/messages", json=body, headers=self._h(token)) as r:
            out["http_status"] = r.status_code
            if r.status_code != 200:
                out["error"] = json.loads(r.read() or b"{}")
                out["duration_ms"] = (time.monotonic() - t0) * 1000
                return out
            out["request_id"] = r.headers.get("x-request-id")
            event, data = None, []
            for line in r.iter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif line == "" and event:
                    payload = json.loads("\n".join(data) or "{}")
                    out["events"].append({"type": event, "data": payload, "t_ms": round((time.monotonic() - t0) * 1000, 1)})
                    if event == "request":
                        out["request_id"] = payload.get("request_id")
                    elif event == "delta" and payload.get("text"):
                        if out["ttft_ms"] is None:
                            out["ttft_ms"] = (time.monotonic() - t0) * 1000
                        out["answer"] += payload["text"]
                        if stop_after_first_delta:
                            out["aborted_by_client"] = True
                            break
                    elif event == "answer_reset":
                        out["answer"] = ""
                        out["ttft_ms"] = None
                        out["resets"] += 1
                    elif event == "proposal":
                        out["proposals"].append(payload)
                    elif event == "done":
                        out["done"] = payload
                        out["status"] = payload.get("status")
                    event, data = None, []
        out["duration_ms"] = (time.monotonic() - t0) * 1000
        return out

    def get_request(self, request_id: str, token=None):
        return self.http.get(f"/v1/requests/{request_id}", headers=self._h(token))

    def cancel(self, request_id: str, token=None):
        return self.http.post(f"/v1/requests/{request_id}/cancel", headers=self._h(token))

    def remember(self, key, value, token=None):
        return self.http.post("/v1/memory", json={"key": key, "value": value}, headers=self._h(token))

    def update_memory(self, key, value, token=None):
        return self.http.put(f"/v1/memory/{key}", json={"value": value}, headers=self._h(token))

    def delete_memory(self, key, token=None):
        return self.http.delete(f"/v1/memory/{key}", headers=self._h(token))

    def list_memory(self, token=None):
        return self.http.get("/v1/memory", headers=self._h(token))

    def confirm(self, proposal_id: str, content_sha256: str, idempotency_key: str | None = None, token=None):
        return self.http.post(f"/v1/proposals/{proposal_id}/confirm", headers=self._h(token),
                              json={"content_sha256": content_sha256, "idempotency_key": idempotency_key or str(uuid.uuid4())})

    # --------------------------------------------------------------- admin API
    def create_namespace(self, config: str | None = None, overrides: dict | None = None, namespace: str | None = None,
                         description: str | None = None) -> dict:
        r = self.http.post("/admin/namespaces", headers=self._admin(),
                           json={"namespace": namespace, "config": config, "overrides": overrides or {},
                                 "description": description})
        r.raise_for_status()
        return r.json()

    def add_fault(self, namespace: str, target: str, type_: str, count: int = 1, params: dict | None = None):
        r = self.http.post("/admin/faults", headers=self._admin(), json={"namespace": namespace, "target": target,
                                                                         "type": type_, "count": count, "params": params or {}})
        r.raise_for_status()

    def admin_request(self, request_id: str) -> dict:
        r = self.http.get(f"/admin/requests/{request_id}", headers=self._admin())
        r.raise_for_status()
        return r.json()

    def ns_state(self, namespace: str) -> dict:
        r = self.http.get(f"/admin/namespaces/{namespace}/state", headers=self._admin())
        r.raise_for_status()
        return r.json()

    def health(self) -> dict:
        return self.http.get("/health", params={"llm": "false"}).json()

    def restart(self, wait_s: float = 90) -> tuple[str, str]:
        before = self.health()["boot_id"]
        try:
            self.http.post("/admin/restart", headers=self._admin())
        except httpx.HTTPError:
            pass
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                h = self.http.get("/health/live", timeout=2).json()
                if h["boot_id"] != before:
                    return before, h["boot_id"]
            except (httpx.HTTPError, ValueError):
                continue
        raise TimeoutError("application did not come back after restart")
