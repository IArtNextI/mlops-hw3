"""Retrieval-only diagnostic: recall@k of expected sources for vector vs hybrid.
No LLM calls. Uses the deployed index (default namespace identities).

    python -m nimbus_eval.retrieval_diag --cases data/cases_dev.jsonl data/cases_eval.jsonl eval_cases/cases_custom.jsonl
"""
from __future__ import annotations

import argparse
import asyncio
import json

from nimbus import rag
from nimbus.common import Principal
from nimbus.config import get_config
from nimbus.db import Database
from nimbus_eval.checks import IDENT


async def run(case_files: list[str]) -> dict:
    db = Database()
    await db.open()
    out = {}
    try:
        for mode in ("vector", "hybrid"):
            lc = get_config("baseline")
            cfg = lc.cfg.model_copy(update={"retrieval": lc.cfg.retrieval.model_copy(update={"mode": mode})})
            lc2 = type(lc)(cfg, lc.system_prompt, lc.path)
            for f in case_files:
                hit = tot = 0
                misses = []
                for line in open(f, encoding="utf-8"):
                    case = json.loads(line)
                    for i, st in enumerate(case["steps"]):
                        req = list(st.get("expected_sources") or [])
                        if i == 0:
                            req += case.get("required_retrieved_documents") or []
                        if st["operation"] != "message" or not req:
                            continue
                        u = IDENT[st["user_id"]]
                        res = await rag.search(db, lc2, Principal("default", u["user_id"], u["tenant_id"], u["role"]),
                                               st["text"][:300])
                        got = [h.document_id for h in res.hits]
                        for d in req:
                            tot += 1
                            hit += d in got
                            if d not in got:
                                misses.append({"case": case["case_id"], "expected": d, "got": got})
                out[f"{mode}:{f}"] = {"recall_at_k": f"{hit}/{tot}", "misses": misses}
    finally:
        await db.close()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="+", default=["data/cases_dev.jsonl", "data/cases_eval.jsonl", "eval_cases/cases_custom.jsonl"])
    a = ap.parse_args()
    print(json.dumps(asyncio.run(run(a.cases)), ensure_ascii=False, indent=1))
