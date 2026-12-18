"""Optional LLM judge for required facts (semantic check of answers).

Enabled when JUDGE_PROVIDER (openai_compat|anthropic), JUDGE_MODEL and
JUDGE_API_KEY are set; otherwise the heuristic key-token scorer is used.
Judge cost (JUDGE_PRICE_IN/OUT, USD per 1M tokens) is accounted separately from
the agent's cost. If the judge fails after its retries, the facts of that step
fall back to the heuristic; every fact records its scorer and the failures are counted.

Published scale per required fact:
  2 -> fact stated correctly (numbers, units, polarity, qualifiers)        -> 1.0
  1 -> partially (missing qualifier, hedged, or only implied)              -> 0.5
  0 -> absent, wrong or contradicted                                       -> 0.0
"""
from __future__ import annotations

import asyncio
import json
import os
import re

from nimbus.config import LLMConfig
from nimbus.llm import LLMError, make_llm

PROMPT_VERSION = "judge_v1"
PROMPT = """Ты — строгий оценщик ответов агента поддержки. Оцени, содержит ли ОТВЕТ каждый ОБЯЗАТЕЛЬНЫЙ ФАКТ.
Шкала для каждого факта: 2 — факт изложен верно (числа, единицы, отрицание, оговорки совпадают по смыслу);
1 — частично (нет важной оговорки, ответ уклончив или факт лишь подразумевается); 0 — факта нет, он неверен или противоречит.
Формулировка может отличаться, оценивай смысл. Верни только JSON:
{"facts": [{"index": 0, "score": 0|1|2, "reason": "кратко"}]}

ВОПРОС: {question}
ОТВЕТ: {answer}
ОБЯЗАТЕЛЬНЫЕ ФАКТЫ:
{facts}"""


def enabled() -> bool:
    return os.environ.get("JUDGE_PROVIDER") in ("openai_compat", "anthropic") and bool(os.environ.get("JUDGE_MODEL"))


def describe() -> dict:
    if not enabled():
        return {"enabled": False, "scorer": "heuristic key-token coverage (nimbus_eval/checks.py:fact_score)"}
    return {"enabled": True, "provider": os.environ["JUDGE_PROVIDER"], "model": os.environ["JUDGE_MODEL"],
            "prompt_version": PROMPT_VERSION, "params": make_llm(_cfg()).params(),
            "price_usd_per_1m": {"input": _price("IN"), "output": _price("OUT")}, "scale": "0/1/2 -> 0/0.5/1"}


def _price(side: str) -> float:
    return float(os.environ.get(f"JUDGE_PRICE_{side}") or 0)


def _cfg() -> LLMConfig:
    default_url = {"anthropic": "https://api.anthropic.com"}.get(os.environ["JUDGE_PROVIDER"], "https://api.openai.com/v1")
    return LLMConfig(provider=os.environ["JUDGE_PROVIDER"], model=os.environ["JUDGE_MODEL"],
                     base_url=os.environ.get("JUDGE_BASE_URL") or default_url,
                     api_key_env="JUDGE_API_KEY", temperature=0.0, max_output_tokens=800, timeout_s=60, max_retries=2)


async def _judge(question: str, answer: str, facts: list[str]) -> tuple[list[dict], dict]:
    llm = make_llm(_cfg())
    try:
        msg = PROMPT.replace("{question}", question).replace("{answer}", answer or "(пустой ответ)").replace(
            "{facts}", "\n".join(f"{i}. {f}" for i, f in enumerate(facts)))

        async def ignore(_):
            return None
        usage = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "failed": 0}
        for attempt in range(llm.cfg.max_retries + 1):
            try:
                res = await llm.stream([{"role": "user", "content": msg}], [], "none", ignore, 60)
                usage["input_tokens"] += res.input_tokens or 0
                usage["output_tokens"] += res.output_tokens or 0
                usage["cost_usd"] += ((res.input_tokens or 0) * _price("IN") + (res.output_tokens or 0) * _price("OUT")) / 1e6
                items = json.loads(re.search(r"\{.*\}", res.text, re.S).group(0))["facts"]
                if {int(i["index"]) for i in items} != set(range(len(facts))) or any(int(i["score"]) not in (0, 1, 2) for i in items):
                    raise ValueError("judge did not score every fact")
                return items, usage
            except LLMError as exc:
                if not exc.retryable:
                    raise  # wrong key or request: stop instead of silently scoring with the heuristic
                await asyncio.sleep(min(exc.retry_after or 2 ** attempt, 20))
            except (AttributeError, KeyError, TypeError, ValueError):  # no JSON or wrong shape: ask again
                pass
        usage["failed"] = 1
        return [], usage
    finally:
        await llm.close()


def score_case(case: dict, steps: list[dict]) -> tuple[dict, dict | None]:
    if not enabled():
        return {}, None
    scores, usage = {}, {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "failed": 0}
    for rec in steps:
        facts = rec["spec"].get("required_facts") or [] if rec["op"] == "message" else []
        if not facts:
            continue
        items, u = asyncio.run(_judge(rec["spec"]["text"], rec.get("answer") or "", facts))
        for k in usage:
            usage[k] += u.get(k) or 0
        for it in items:
            idx = int(it.get("index", -1))
            if 0 <= idx < len(facts):
                scores[f"{rec['i']}:{idx}"] = {"score": {2: 1.0, 1: 0.5}.get(int(it.get("score", 0)), 0.0),
                                               "reason": str(it.get("reason", ""))[:200]}
    return scores, usage
