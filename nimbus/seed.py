"""`make seed`: migrate, index the corpus for every config's index version, and
seed the domain service. Idempotent: re-running creates no duplicates and never
touches dialogs, memory or tickets created by users.

    python -m nimbus.seed [--corpus data/knowledge.jsonl] [--skip-domain]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os

import httpx

from nimbus import rag
from nimbus.config import available_configs, get_config
from nimbus.db import Database


async def main(corpus: str, skip_domain: bool, withdraw_missing: bool = True) -> dict:
    db = Database()
    await db.open()
    try:
        report = {"migrations": await db.migrate()}
        docs, corpus_version = rag.read_corpus(corpus)
        configs = [get_config(n) for n in available_configs()]
        report["corpus"] = await rag.apply_documents(db, docs, configs, corpus_version, withdraw_missing=withdraw_missing)
        errors = [v["vector_error"] for v in report["corpus"]["indexes"].values() if v.get("vector_error")]
        if not skip_domain:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.post(os.environ.get("DOMAIN_API_URL", "http://domain-api:8100") + "/admin/seed",
                                 json={"namespace": "default"},
                                 headers={"X-Admin-Token": os.environ.get("DOMAIN_ADMIN_TOKEN", "")})
                r.raise_for_status()
                report["domain"] = r.json()
        if errors:
            report["error"] = "vector store not updated: " + "; ".join(errors)
        return report
    finally:
        await db.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default="data/knowledge.jsonl")
    ap.add_argument("--skip-domain", action="store_true")
    ap.add_argument("--incremental", action="store_true", help="upsert only; do not withdraw missing documents")
    a = ap.parse_args()
    out = asyncio.run(main(a.corpus, a.skip_domain, withdraw_missing=not a.incremental))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    raise SystemExit(1 if out.get("error") else 0)
