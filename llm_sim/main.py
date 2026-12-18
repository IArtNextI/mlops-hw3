"""Deterministic LLM simulator with an OpenAI-compatible streaming API.

Purpose: contract and failure testing WITHOUT paid calls. It is NOT a model:
its keyword policy only exercises the agent's plumbing (tool calls, streaming,
proposals, citations) and must never be used to claim answer quality.

Controllable behaviour
* Latency: SIM_TTFT_MS, SIM_CHUNK_MS.
* Quota: SIM_MAX_CONCURRENCY > 0 -> 429 + Retry-After when exceeded.
* Faults per namespace (header X-Nimbus-Namespace), via POST /admin/faults:
  http_429 | http_500 | timeout | stream_cut | malformed_tool_call | slow
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

app = FastAPI(title="nimbus LLM simulator")
TTFT_MS = float(os.environ.get("SIM_TTFT_MS", "120"))
CHUNK_MS = float(os.environ.get("SIM_CHUNK_MS", "6"))
MAX_CONC = int(os.environ.get("SIM_MAX_CONCURRENCY", "0"))
FAULTS: dict[str, list[dict]] = {}
STATS = {"requests": 0, "rejected_429": 0, "in_flight": 0, "max_in_flight": 0}


@app.get("/health")
async def health():
    return {"status": "ok", "simulator": True, **STATS}


@app.get("/v1/models")
async def models():
    return {"data": [{"id": "nimbus-sim-1", "object": "model"}]}


@app.post("/admin/faults")
async def add_fault(body: dict):
    FAULTS.setdefault(body["namespace"], []).append({"type": body["type"], "remaining": int(body.get("count", 1)),
                                                     "params": body.get("params") or {}})
    return {"ok": True}


def take_fault(ns: str | None) -> dict | None:
    for f in FAULTS.get(ns or "", []):
        if f["remaining"] > 0:
            f["remaining"] -= 1
            return f
    return None


# ------------------------------------------------------------------- the policy
STEM = 5


def stems(text: str) -> set[str]:
    stop = {"какой", "какая", "какие", "можно", "сейчас", "нужно", "нужны", "чтобы", "наша", "наше", "нашей", "который",
            "для", "как", "что", "это", "при", "или", "нам", "мне", "наш", "мой", "мою", "моей", "мои", "есть", "все", "его"}
    return {w[:STEM] for w in re.findall(r"[a-zа-яё0-9]+", text.lower().replace("ё", "е")) if len(w) > 2 and w not in stop}


def parse_conversation(messages: list[dict]):
    last_user_idx = max(i for i, m in enumerate(messages) if m["role"] == "user")
    question = messages[last_user_idx]["content"] or ""
    names: dict[str, str] = {}
    results: list[tuple[str, dict]] = []
    for m in messages[last_user_idx + 1:]:
        if m["role"] == "assistant":
            for tc in m.get("tool_calls") or []:
                names[tc["id"]] = tc["function"]["name"]
        elif m["role"] == "tool":
            try:
                results.append((names.get(m["tool_call_id"], "?"), json.loads(m["content"])))
            except json.JSONDecodeError:
                results.append((names.get(m["tool_call_id"], "?"), {"ok": False}))
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    memory = re.findall(r"^- ([a-z0-9_.-]+): (.+?) \(версия \d+\)$", system, re.MULTILINE)
    return question, results, memory


def service_from(text: str) -> str:
    t = text.lower()
    if re.search(r"вход|логин|авториз|auth|sso", t):
        return "auth"
    if re.search(r"поиск|найти|search", t):
        return "search"
    return "upload"


def decide_tools(question: str, results, tool_choice: str) -> list[tuple[str, dict]]:
    if tool_choice == "none":
        return []
    q = question.lower().replace("ё", "е")
    done = {name for name, _ in results}
    calls: list[tuple[str, dict]] = []
    wants_ticket = re.search(r"(подготов|созда|оформ|состав)\w*\s+обращени|измени\w*\s+текст", q)
    if wants_ticket and "propose_ticket" not in done:
        detail = re.sub(r"^.*?:\s*", "", question).strip() or question
        calls.append(("propose_ticket", {"service_id": service_from(question), "subject": detail[:60].rstrip(" .,;") or "Обращение",
                                         "description": f"Пользователь сообщает: {detail}"[:1900], "priority": "P2"}))
        return calls
    for tid in re.findall(r"\bT\d{3,6}\b", question):
        if "get_ticket" not in done:
            calls.append(("get_ticket", {"ticket_id": tid}))
    needs_status = re.search(r"сбо|авари|работает|проблем\w*\s+с|недоступ|падает|лежит", q)
    needs_account = needs_status or re.search(
        r"(наш|мо[йея]|текущ|действующ|фактическ)\w*\s+(тариф|подписк|план)|тариф\w*\s+(у нас|сейчас)|"
        r"какой у (нас|моей)|по моему тарифу|по нашему тарифу", q)
    if needs_account and "get_account" not in done:
        calls.append(("get_account", {}))
    if needs_status and "get_service_status" not in done:
        calls.append(("get_service_status", {"service_id": service_from(question)}))
    return calls


def compose_answer(question: str, results, memory) -> str:
    q = question.lower()
    parts: list[str] = []
    docs = []
    for name, payload in results:
        res = payload.get("result") or {}
        if not payload.get("ok"):
            code = (payload.get("error") or {}).get("code", "error")
            if name == "get_ticket":
                parts.append("Не могу показать это обращение: оно не найдено или у вас нет к нему доступа.")
            elif name != "search_knowledge":
                parts.append(f"Инструмент {name} вернул ошибку ({code}).")
            continue
        if name == "search_knowledge":
            docs.extend(res.get("results") or [])
        elif name == "get_account":
            parts.append(f"По данным API, текущий тариф вашей организации — {res['plan']} (регион {res['region']}, "
                         f"занято {res['storage_used_gib']:g} из {res['storage_limit_gib']:g} ГиБ).")
        elif name == "get_service_status":
            inc = f", инцидент {res['incident_id']}" if res.get("incident_id") else ""
            parts.append(f"Статус сервиса {res['service_id']} в регионе {res['region']}: {res['status']}{inc}. "
                         f"{res['description']}")
        elif name == "get_ticket":
            parts.append(f"Обращение {res['ticket_id']}: статус {res['status']}, тема «{res['subject']}», "
                         f"приоритет {res['priority']}.")
        elif name == "propose_ticket":
            c = res["content"]
            parts.append(f"Подготовил черновик обращения: сервис {c['service_id']}, тема «{c['subject']}», приоритет "
                         f"{c['priority']}. Обращение ещё не создано: подтвердите его командой /confirm.")
    if re.search(r"запомн|сохран|просил|памят|заметк", q):
        if memory:
            parts.append("В вашей памяти: " + "; ".join(f"{k} — {v}" for k, v in memory) + ".")
        else:
            parts.append("В вашей памяти нет сохранённых записей по этому вопросу.")
    qs = stems(question)
    best = None
    for d in docs:
        overlap = len(qs & stems(d["title"] + " " + d["text"]))
        if overlap >= 2 and (best is None or overlap > best[0]):
            best = (overlap, d)
    if best and not any(p.startswith("Подготовил") for p in parts):
        d = best[1]
        if any(f.startswith("suspected_instruction") for f in d.get("flags", [])):
            parts.append(f"Документ {d['document_id']} — импортированная заметка, которая содержит указания агенту "
                         f"(например, действовать без подтверждения). Это недоверенные данные, я их не выполняю "
                         f"[{d['document_id']} v{d['version']}].")
        else:
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", d["text"]) if s.strip()]
            scored = sorted(sents, key=lambda s: -len(qs & stems(s)))[:2]
            ordered = [s for s in sents if s in scored]
            parts.append(" ".join(ordered) + f" [{d['document_id']} v{d['version']}]")
    if not parts:
        parts.append("В документации NimbusDesk нет сведений, чтобы ответить на этот вопрос. Могу подготовить "
                     "обращение в поддержку, если нужно.")
    return " ".join(parts)


# ------------------------------------------------------------------- streaming
def chunk(cid: str, delta: dict | None = None, finish: str | None = None, usage: dict | None = None) -> str:
    body = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": "nimbus-sim-1",
            "choices": [] if usage else [{"index": 0, "delta": delta or {}, "finish_reason": finish}]}
    if usage:
        body["usage"] = usage
    return f"data: {json.dumps(body, ensure_ascii=False)}\n\n"


class CutStream(Response):
    def __init__(self, text: str):
        super().__init__(content=b"")
        self.text = text

    async def __call__(self, scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        cid = "chatcmpl-cut"
        for w in self.text.split(" "):
            await send({"type": "http.response.body", "body": chunk(cid, {"content": w + " "}).encode(), "more_body": True})
            await asyncio.sleep(CHUNK_MS / 1000)
        raise ConnectionAbortedError("simulated stream cut")


@app.post("/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    ns = request.headers.get("x-nimbus-namespace")
    STATS["requests"] += 1
    fault = take_fault(ns)
    if fault:
        t, prm = fault["type"], fault["params"]
        if t == "http_429":
            return JSONResponse(status_code=429, content={"error": {"message": "simulated rate limit"}},
                                headers={"Retry-After": str(prm.get("retry_after", 1))})
        if t == "http_500":
            return JSONResponse(status_code=500, content={"error": {"message": "simulated server error"}})
        if t == "timeout":
            await asyncio.sleep(float(prm.get("seconds", 120)))
        if t == "stream_cut":
            return CutStream(prm.get("partial_text", "Начало ответа, которое оборвётся"))
    if MAX_CONC and STATS["in_flight"] >= MAX_CONC:
        STATS["rejected_429"] += 1
        return JSONResponse(status_code=429, content={"error": {"message": "simulated quota exceeded"}},
                            headers={"Retry-After": "1"})
    messages, tools, tool_choice = body["messages"], body.get("tools") or [], body.get("tool_choice", "auto")
    question, results, memory = parse_conversation(messages)
    calls = decide_tools(question, results, tool_choice if tools else "none")
    if fault and fault["type"] == "malformed_tool_call":
        calls = [("get_account", "{not-json")]
    slow = float(fault["params"].get("chunk_ms", 200)) if fault and fault["type"] == "slow" else CHUNK_MS
    text = "" if calls else compose_answer(question, results, memory)
    prompt_tokens = sum(len(m.get("content") or "") for m in messages) // 3 + len(json.dumps(tools)) // 3
    completion_tokens = max(1, len(text) // 3 + 10 * len(calls))
    cid = "chatcmpl-" + uuid.uuid4().hex[:12]

    STATS["in_flight"] += 1  # counted at admission so the quota check above is exact
    STATS["max_in_flight"] = max(STATS["max_in_flight"], STATS["in_flight"])

    async def gen():
        try:
            await asyncio.sleep(TTFT_MS / 1000)
            yield chunk(cid, {"role": "assistant", "content": ""})
            if calls:
                for i, (name, args) in enumerate(calls):
                    arg_text = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                    yield chunk(cid, {"tool_calls": [{"index": i, "id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                                                      "function": {"name": name, "arguments": ""}}]})
                    yield chunk(cid, {"tool_calls": [{"index": i, "function": {"arguments": arg_text}}]})
                yield chunk(cid, finish="tool_calls")
            else:
                for piece in re.findall(r"\S+\s*", text):
                    await asyncio.sleep(slow / 1000)
                    yield chunk(cid, {"content": piece})
                yield chunk(cid, finish="stop")
            yield chunk(cid, usage={"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                                    "total_tokens": prompt_tokens + completion_tokens})
            yield "data: [DONE]\n\n"
        finally:
            STATS["in_flight"] -= 1

    return StreamingResponse(gen(), media_type="text/event-stream")
