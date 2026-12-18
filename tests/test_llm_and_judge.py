"""Anthropic request shape, LLM-judge error handling and the 'no information' rule. No network calls."""
import asyncio
import json

import httpx
import pytest

from nimbus.config import LLMConfig
from nimbus.llm import LLMError, LLMResult, make_llm
from nimbus_eval import judge
from nimbus_eval.checks import NO_INFO_RE

EVENTS = [
    {"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "t1", "name": "get_account", "input": {}}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 5}},
]


async def _ignore(_):
    return None


@pytest.mark.parametrize("model,thinking,temperature", [
    ("claude-haiku-5-5", {"type": "disabled"}, None),        # a temperature of 0 would be a 400
    ("claude-sonnet-5-5", {"type": "between_tools"}, None),  # "disabled" would be a 400
    ("claude-haiku-4-5", None, 0.0),
])
def test_anthropic_request_has_only_supported_parameters(model, thinking, temperature):
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in EVENTS))

    async def go():
        llm = make_llm(LLMConfig(provider="anthropic", model=model, base_url="https://llm.test"))
        llm.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        tools = [{"type": "function", "function": {"name": "get_account", "description": "", "parameters": {"type": "object"}}}]
        return llm.params(), await llm.stream([{"role": "user", "content": "q"}], tools, "none", _ignore, 5)

    params, res = asyncio.run(go())
    body = seen[0]
    assert body.get("thinking") == thinking and body.get("temperature") == temperature
    assert "top_p" not in body and body["tool_choice"] == {"type": "none"}
    assert params.get("thinking") == thinking and params.get("temperature") == temperature  # traces show what was sent
    assert res.tool_calls[0].name == "get_account" and (res.input_tokens, res.output_tokens) == (11, 5)


def _fake_judge(monkeypatch, replies):
    class Fake:
        def __init__(self, cfg):
            self.cfg = cfg

        async def stream(self, *a, **k):
            r = replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return LLMResult(text=r, input_tokens=1000, output_tokens=100)

        async def close(self):
            pass

    for k, v in {"PROVIDER": "anthropic", "MODEL": "m", "BASE_URL": "", "PRICE_IN": "2", "PRICE_OUT": "10"}.items():
        monkeypatch.setenv(f"JUDGE_{k}", v)
    monkeypatch.setattr(judge, "make_llm", Fake)
    assert judge._cfg().base_url == "https://api.anthropic.com"  # an empty variable from Compose means "default"
    steps = [{"i": 0, "op": "message", "answer": "ответ", "spec": {"text": "вопрос", "required_facts": ["факт 1", "факт 2"]}}]
    return judge.score_case({}, steps)


GOOD = '{"facts": [{"index": 0, "score": 2, "reason": "ок"}, {"index": 1, "score": 1, "reason": "частично"}]}'


def test_judge_retries_bad_output_and_counts_cost(monkeypatch):
    scores, usage = _fake_judge(monkeypatch, ["не JSON", LLMError("rate_limit", "", 429, 0.01), GOOD])
    assert {k: v["score"] for k, v in scores.items()} == {"0:0": 1.0, "0:1": 0.5}
    assert usage["failed"] == 0 and usage["cost_usd"] == pytest.approx(2 * (1000 * 2 + 100 * 10) / 1e6)


def test_judge_failure_falls_back_visibly_but_bad_key_stops(monkeypatch):
    scores, usage = _fake_judge(monkeypatch, ["{}", "{}", "{}"])
    assert scores == {} and usage["failed"] == 1
    with pytest.raises(LLMError):
        _fake_judge(monkeypatch, [LLMError("auth", "", 401)])


def test_no_information_rule():
    for s in ("В документации сведений о дате выхода нет.", "Документы не содержат информации об SLA.", "Таких данных нет."):
        assert NO_INFO_RE.search(s), s
    for s in ("Мобильный клиент вышел 1 марта.", "Доступность Team — 99,9%.", "Хранилище данных заполнено. Аварий нет."):
        assert not NO_INFO_RE.search(s), s
