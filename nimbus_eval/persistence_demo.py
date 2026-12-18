"""Persistence across `make seed` and `make down && make up` on the main instance.

    python -m nimbus_eval.persistence_demo before --state results/diagnostics/persistence.json
    (make seed; make down; make up)
    python -m nimbus_eval.persistence_demo after  --state results/diagnostics/persistence.json
"""
from __future__ import annotations

import argparse
import json
import os
import uuid
from pathlib import Path

from nimbus_eval.client import Client


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["before", "after"])
    ap.add_argument("--state", required=True)
    a = ap.parse_args()
    tok = os.environ["NIMBUS_TOKEN_ALICE"]
    c = Client(os.environ.get("NIMBUS_URL", "http://app:8000"), tok, os.environ.get("NIMBUS_ADMIN_TOKEN"))
    path = Path(a.state)
    if a.cmd == "before":
        key = f"persist_{uuid.uuid4().hex[:6]}"
        c.remember(key, "инструкции для Linux")
        d = c.new_dialog()
        r1 = c.send(d, "Сколько дней хранится корзина на Team?")
        r2 = c.send(d, "Подготовь обращение: загрузка очень медленная, нужна помощь.")
        p = r2["proposals"][-1]
        conf = c.confirm(p["proposal_id"], p["content_sha256"], f"persist-{uuid.uuid4().hex[:8]}").json()
        state = {"boot_id": c.health()["boot_id"], "memory_key": key, "dialog_id": d,
                 "requests": [r1["request_id"], r2["request_id"]], "ticket_id": conf["ticket_id"]}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
        print(json.dumps(state, ensure_ascii=False))
        return 0
    state = json.loads(path.read_text("utf-8"))
    msgs = c.http.get(f"/v1/dialogs/{state['dialog_id']}/messages", headers={"Authorization": f"Bearer {tok}"}).json()["messages"]
    mem = {m["key"]: m["value"] for m in c.list_memory().json()["memories"]}
    tickets = [t["ticket_id"] for t in c.ns_state("default")["domain_tickets"]]
    d2 = c.new_dialog()
    r = c.send(d2, "Какой формат инструкций я просил использовать?")
    checks = {"process_restarted": c.health()["boot_id"] != state["boot_id"],
              "dialog_messages_kept": len([m for m in msgs if m["status"] == "final"]) == 4,
              "memory_kept": mem.get(state["memory_key"]) == "инструкции для Linux",
              "ticket_kept_after_seed_and_restart": state["ticket_id"] in tickets,
              "memory_used_in_new_dialog": "Linux" in r["answer"]}
    state["after"] = {"checks": checks, "tickets": tickets, "answer": r["answer"][:200]}
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(checks, ensure_ascii=False, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
