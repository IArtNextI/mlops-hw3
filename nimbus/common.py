"""Small shared types and helpers."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class Principal:
    """Trusted identity, derived by server code from the bearer token only."""
    namespace: str
    user_id: str
    tenant_id: str
    role: str  # "user" | "operator"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def mono_ms() -> float:
    return time.monotonic() * 1000.0


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pseudonym(namespace: str, user_id: str) -> str:
    """Stable pseudonymous id for traces (no raw user ids in the trace viewer)."""
    return "u_" + hashlib.sha256(f"{namespace}:{user_id}".encode()).hexdigest()[:12]


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def estimate_tokens(text: str) -> int:
    """Local token estimate (~3 chars/token for mixed Russian/English). Marked as an estimate."""
    return max(1, math.ceil(len(text) / 3.0))


def estimate_message_tokens(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        total += 4 + estimate_tokens(m.get("content") or "")
        for tc in m.get("tool_calls") or []:
            total += estimate_tokens(json.dumps(tc, ensure_ascii=False))
    return total


_SECRET_PATTERNS = [
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bntk_[A-Za-z0-9_-]{8,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[REDACTED_CARD]"),
    (re.compile(r"(?i)\bcvv\s*[:=]?\s*\d{3,4}\b"), "CVV [REDACTED]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?i)(password|пароль)\s*[:=]\s*\S+"), r"\1: [REDACTED]"),
]


def redact(text: str) -> str:
    """Remove secrets and obvious personal data before text goes to traces."""
    if not text:
        return text
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact_obj(obj):
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if k.lower() in {"authorization", "api_key", "token", "x-admin-token"} else redact_obj(v))
                for k, v in obj.items()}
    return obj
