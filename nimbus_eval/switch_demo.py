"""Config switch / rollback demonstration (driven by scripts/demo_switch_rollback.sh).

    python -m nimbus_eval.switch_demo step --state results/release/switch_demo.json --text "..."
    python -m nimbus_eval.switch_demo report --state results/release/switch_demo.json

Every `step` sends one message in the SAME dialog as the deployed config is
switched baseline -> candidate -> baseline between steps; `report` verifies
the dialog kept every turn and each request recorded the config that served it.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from nimbus_eval.client import Client


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["step", "report"])
    ap.add_argument("--state", required=True)
    ap.add_argument("--text", default="")
    a = ap.parse_args()
    tok = os.environ["NIMBUS_TOKEN_ALICE"]
    c = Client(os.environ.get("NIMBUS_URL", "http://app:8000"), tok, os.environ.get("NIMBUS_ADMIN_TOKEN"))
    path = Path(a.state)
    state = json.loads(path.read_text("utf-8")) if path.exists() else {"dialog_id": None, "turns": []}
    if a.cmd == "step":
        if not state["dialog_id"]:
            state["dialog_id"] = c.new_dialog()
        h = c.health()
        r = c.send(state["dialog_id"], a.text)
        state["turns"].append({"deployed_config": h["config_version"], "boot_id": h["boot_id"], "text": a.text,
                               "request_id": r["request_id"], "status": r["status"],
                               "request_config_version": (r["done"] or {}).get("config_version")})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
        print(json.dumps(state["turns"][-1], ensure_ascii=False))
        return 0
    msgs = c.http.get(f"/v1/dialogs/{state['dialog_id']}/messages", headers={"Authorization": f"Bearer {tok}"}).json()["messages"]
    state["dialog_messages"] = [{"role": m["role"], "status": m["status"], "config_version": m["config_version"],
                                 "content": m["content"][:120]} for m in msgs]
    versions = [t["request_config_version"] for t in state["turns"]]
    state["checks"] = {
        "all_turns_kept": len([m for m in msgs if m["status"] == "final"]) == 2 * len(state["turns"]),
        "configs_sequence": versions,
        "switch_then_rollback": len(versions) >= 3 and versions[0] == versions[-1] and versions[1] != versions[0],
        "process_restarted_each_switch": len({t["boot_id"] for t in state["turns"]}) == len(state["turns"]),
    }
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(state["checks"], ensure_ascii=False, indent=1))
    return 0 if all(v for k, v in state["checks"].items() if k != "configs_sequence") else 1


if __name__ == "__main__":
    raise SystemExit(main())
