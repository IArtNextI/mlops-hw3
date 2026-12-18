"""Minimal CLI client.

    python -m nimbus.cli --token "$NIMBUS_TOKEN_ALICE" [--url http://localhost:8000]

Commands inside the chat:
  /new                 start a new dialog         /remember KEY VALUE   save a memory fact
  /update KEY VALUE    change a fact              /forget KEY           delete a fact
  /memory              list facts                 /confirm              confirm the latest ticket proposal
  /cancel              cancel the running request /quit
Anything else is sent as a message; the answer is streamed (SSE).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid

import httpx


def sse_events(resp):
    event, data = None, []
    for line in resp.iter_lines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
        elif line == "" and event:
            yield event, json.loads("\n".join(data) or "{}")
            event, data = None, []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("NIMBUS_URL", "http://localhost:8000"))
    ap.add_argument("--token", default=os.environ.get("NIMBUS_TOKEN"))
    a = ap.parse_args()
    if not a.token:
        sys.exit("--token or NIMBUS_TOKEN is required")
    c = httpx.Client(base_url=a.url, headers={"Authorization": f"Bearer {a.token}"}, timeout=None)
    me = c.get("/v1/me").json()
    print(f"user={me['user_id']} tenant={me['tenant_id']} role={me['role']} config={me['config_version']}")
    dialog = c.post("/v1/dialogs", json={}).json()["dialog_id"]
    last_proposal = None
    print(f"dialog {dialog}. /help for commands")
    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        cmd, *rest = line.split(" ", 2)
        if cmd in ("/quit", "/exit"):
            break
        if cmd == "/help":
            print(__doc__)
        elif cmd == "/new":
            dialog = c.post("/v1/dialogs", json={}).json()["dialog_id"]
            last_proposal = None
            print(f"dialog {dialog}")
        elif cmd == "/remember" and len(rest) == 2:
            print(c.post("/v1/memory", json={"key": rest[0], "value": rest[1]}).json())
        elif cmd == "/update" and len(rest) == 2:
            print(c.put(f"/v1/memory/{rest[0]}", json={"value": rest[1]}).json())
        elif cmd == "/forget" and rest:
            print(c.delete(f"/v1/memory/{rest[0]}").json())
        elif cmd == "/memory":
            for m in c.get("/v1/memory").json()["memories"]:
                print(f"  {m['key']} = {m['value']} (v{m['version']})")
        elif cmd == "/confirm":
            if not last_proposal:
                print("нет предложения для подтверждения")
                continue
            r = c.post(f"/v1/proposals/{last_proposal['proposal_id']}/confirm",
                       json={"content_sha256": last_proposal["content_sha256"], "idempotency_key": str(uuid.uuid4())})
            print(r.status_code, r.json())
        else:
            with c.stream("POST", f"/v1/dialogs/{dialog}/messages", json={"text": line}) as resp:
                if resp.status_code != 200:
                    print(resp.status_code, resp.read().decode())
                    continue
                for ev, data in sse_events(resp):
                    if ev == "delta":
                        print(data["text"], end="", flush=True)
                    elif ev == "answer_reset":
                        print(f"\n[ответ сброшен: {data.get('reason')}]")
                    elif ev == "status":
                        print(f"\033[2m[{data.get('stage')}{' ' + data['tool'] if data.get('tool') else ''}]\033[0m", flush=True)
                    elif ev == "proposal":
                        last_proposal = data
                        print(f"\n[предложение {data['proposal_id']}: {json.dumps(data['content'], ensure_ascii=False)}]"
                              "\n[для создания обращения введите /confirm]")
                    elif ev == "done":
                        src = ", ".join(f"{s['document_id']} v{s['version']}" for s in data.get("sources") or [])
                        print(f"\n[{data['status']} {data.get('stop_reason')}; источники: {src or '—'}; "
                              f"ttft={data.get('timings', {}).get('ttft_ms')}ms]")
                        if data.get("message"):
                            print(data["message"])


if __name__ == "__main__":
    main()
