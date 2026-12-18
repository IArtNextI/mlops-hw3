"""Content hash of the source tree: identifies the code that produced a result,
independently of whether the working copy is committed."""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ["nimbus", "domain_api", "llm_sim", "nimbus_eval", "config", "eval_cases", "docker", "requirements.txt", "requirements.lock",
         "docker-compose.yml", "Makefile"]


def code_version() -> str:
    h = hashlib.sha256()
    for part in PARTS:
        p = ROOT / part
        files = sorted(x for x in (p.rglob("*") if p.is_dir() else [p]) if x.is_file()
                       and "__pycache__" not in x.parts and x.suffix not in {".pyc", ".crt"})
        for f in files:
            h.update(str(f.relative_to(ROOT)).encode())
            h.update(f.read_bytes())
    return "src-" + h.hexdigest()[:12]


def corpus_hash(path: str | Path = ROOT / "data" / "knowledge.jsonl") -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


if __name__ == "__main__":
    print(code_version())
