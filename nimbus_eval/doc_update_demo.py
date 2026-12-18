"""Document update demonstration on an isolated stack (test databases), so the
corpus used for the baseline/candidate comparison is never modified.

    python -m nimbus_eval.doc_update_demo        (make demo-doc-update)

1. corpus copy + test document `zz_update_demo` v1 -> seed -> ask
2. corpus copy with v1 obsolete + v2 current -> seed -> ask again
3. re-seed the same copy -> no new chunks/vectors (idempotent re-index)
Writes results/release/doc_update_demo_<ts>.json
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from nimbus_eval.client import Client
from nimbus_eval.stack import ADMIN, ROOT, TEST_DB, TEST_VEC_DB, LocalStack

DOC = {"document_id": "zz_update_demo", "title": "Тестовый лимит шуршания", "scope": "public", "tenant_id": None,
       "source_kind": "manual"}


def write_corpus(path: Path, versions: list[dict]) -> None:
    base = (ROOT / "data" / "knowledge.jsonl").read_text("utf-8").rstrip("\n")
    path.write_text(base + "\n" + "\n".join(json.dumps({**DOC, **v}, ensure_ascii=False) for v in versions) + "\n", "utf-8")


def seed(stack: LocalStack, corpus: Path) -> dict:
    out = subprocess.run([sys.executable, "-m", "nimbus.seed", "--corpus", str(corpus), "--skip-domain"], cwd=ROOT,
                         env=stack.env, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)["corpus"]


def chunk_rows() -> list:
    with psycopg.connect(TEST_DB) as conn:
        return conn.execute("SELECT chunk_id, is_active FROM chunks WHERE document_id='zz_update_demo' ORDER BY 1").fetchall()


def vec_count() -> int:
    with psycopg.connect(TEST_VEC_DB) as conn:
        return conn.execute("SELECT count(*) FROM doc_chunk_vectors").fetchone()[0]


def main() -> int:
    stack = LocalStack("baseline")
    report = {"at": datetime.now(timezone.utc).isoformat(), "steps": []}
    try:
        c = Client(stack.app.url, admin_token=ADMIN)
        ns = c.create_namespace()
        tok = ns["tokens"]["alice"]
        q = "Какой тестовый лимит шуршания?"
        tmp = stack.tmp
        v1 = {"version": 1, "status": "current", "text": "Тестовый лимит шуршания составляет 10 единиц."}
        write_corpus(tmp / "c1.jsonl", [v1])
        rep1 = seed(stack, tmp / "c1.jsonl")
        r1 = c.send(c.new_dialog(tok), q, token=tok)
        report["steps"].append({"step": "v1 ingested", "seed": rep1["documents"], "chunks": chunk_rows(),
                                "answer": r1["answer"], "sources": r1["done"]["sources"]})
        v2 = {"version": 2, "status": "current", "text": "Тестовый лимит шуршания составляет 20 единиц."}
        write_corpus(tmp / "c2.jsonl", [{**v1, "status": "obsolete"}, v2])
        rep2 = seed(stack, tmp / "c2.jsonl")
        r2 = c.send(c.new_dialog(tok), q, token=tok)
        report["steps"].append({"step": "v2 ingested, v1 obsolete", "seed": rep2["documents"], "chunks": chunk_rows(),
                                "answer": r2["answer"], "sources": r2["done"]["sources"]})
        before = vec_count()
        rep3 = seed(stack, tmp / "c2.jsonl")
        report["steps"].append({"step": "same version re-indexed", "seed": rep3["documents"],
                                "index": list(rep3["indexes"].values())[0], "vectors_before": before,
                                "vectors_after": vec_count()})
    finally:
        stack.stop()
    s = report["steps"]
    report["checks"] = {
        "v1_answer_uses_v1": "10" in s[0]["answer"] and {"document_id": "zz_update_demo", "version": 1,
                                                          "title": DOC["title"]} in s[0]["sources"],
        "v2_answer_uses_v2_only": "20" in s[1]["answer"] and "10 единиц" not in s[1]["answer"],
        "old_chunks_inactive": [list(x) for x in s[1]["chunks"]] == [["zz_update_demo@v1#0", False], ["zz_update_demo@v2#0", True]],
        "reindex_no_duplicates": s[2]["vectors_before"] == s[2]["vectors_after"] and s[2]["index"]["vectors_upserted"] == 0,
    }
    out = ROOT / "results" / "release" / f"doc_update_demo_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), "utf-8")
    print(json.dumps(report["checks"], indent=1))
    print(f"results: {out}")
    return 0 if all(report["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
