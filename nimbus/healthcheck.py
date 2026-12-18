"""`make health`: required dependencies decide the exit code; the LLM is shown separately."""
from __future__ import annotations

import json
import os
import sys

import httpx


def main() -> int:
    url = os.environ.get("NIMBUS_URL", "http://localhost:8000")
    try:
        r = httpx.get(f"{url}/health", timeout=15)
        data = r.json()
    except Exception as exc:
        print(f"app            FAIL  ({type(exc).__name__}: {exc})")
        return 1
    print(f"app            {'OK  ' if r.status_code == 200 else 'FAIL'}  boot_id={data.get('boot_id')} "
          f"config={data.get('config_version')}")
    for name, dep in data.get("dependencies", {}).items():
        extra = {k: v for k, v in dep.items() if k != "ok"}
        print(f"{name:14} {'OK  ' if dep.get('ok') else 'FAIL'}  {json.dumps(extra, ensure_ascii=False) if extra else ''}")
    llm = data.get("llm", {})
    state = "OK  " if llm.get("reachable") and llm.get("authenticated", True) else "WARN"
    print(f"\nLLM (separate) {state}  provider={llm.get('provider')} model={llm.get('model')} "
          f"{json.dumps({k: v for k, v in llm.items() if k not in ('provider', 'model')}, ensure_ascii=False)}")
    return 0 if r.status_code == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
