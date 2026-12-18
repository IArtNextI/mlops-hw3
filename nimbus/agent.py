"""Agent loop: context assembly, LLM steps with tools, budgets, streaming.

Per user request:
  history -> memory -> retrieval (search_knowledge, actor=pipeline) -> context
  -> up to max_llm_calls LLM steps; each step may call tools via the gateway
  -> citation check -> persist (only a completed request becomes history).

Where each limit is enforced
  before a call : estimated input tokens (context trimmed, else stop), projected
                  cost, remaining time, concurrency semaphore, admission control;
  between steps : number of LLM calls, tool calls, identical calls, spent cost;
  provider side : max output tokens; actual tokens and cost are only known
                  after the response (cost is an estimate, not a hard money cap).
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import date

from opentelemetry.trace import Status, StatusCode

from nimbus import proposals, store
from nimbus.common import Principal, estimate_message_tokens, estimate_tokens, pseudonym
from nimbus.config import LoadedConfig
from nimbus.llm import BaseLLM, LLMError, LLMResult, injected_fault, make_llm
from nimbus.memory import MemoryStore
from nimbus.tools import ToolContext, ToolGateway, model_tools
from nimbus.tracing import current_request_id, jattr, sattr, tracer

log = logging.getLogger("nimbus.agent")
CITATION_RE = re.compile(r"\[(?:источник:\s*)?([a-z][a-z0-9_]*)\s+v(\d+)\]", re.IGNORECASE)


class LimitExceeded(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(reason)
        self.reason, self.message = reason, message


LIMIT_MESSAGES = {
    "step_limit": "Запрос остановлен: достигнут лимит шагов агента. Уточните вопрос или разбейте его на части.",
    "deadline": "Запрос остановлен: превышено допустимое время выполнения.",
    "input_token_budget": "Запрос остановлен: контекст превышает допустимый размер входа модели.",
    "cost_budget": "Запрос остановлен: исчерпан бюджет стоимости запроса.",
    "provider_call_budget": "Запрос остановлен: исчерпан лимит обращений к модели (с учётом повторов).",
}


@dataclass
class Event:
    type: str
    data: dict

    def sse(self) -> str:
        return f"event: {self.type}\ndata: {json.dumps(self.data, ensure_ascii=False, default=str)}\n\n"


TERMINAL = {"done"}


class RequestRun:
    def __init__(self, request_id: str, dialog_id: str, principal: Principal, lc: LoadedConfig, user_text: str,
                 corpus_version: str | None):
        self.request_id, self.dialog_id, self.principal, self.lc = request_id, dialog_id, principal, lc
        self.user_text, self.corpus_version = user_text, corpus_version
        self.queue: asyncio.Queue[Event] = asyncio.Queue()
        self.t_received = time.monotonic()
        self.deadline = self.t_received + lc.cfg.agent.request_deadline_s
        self.first_token_at: float | None = None
        self.answer = ""
        self.resets = 0
        self.cancel_reason: str | None = None
        self.task: asyncio.Task | None = None
        self.finished = asyncio.Event()
        self.llm_calls = self.retries = self.input_tokens = self.output_tokens = 0
        self.tokens_estimated = False
        self.cost = 0.0
        self.cost_known = True
        self.llm_ms = 0.0
        self.trace_id: str | None = None
        self.ctx: ToolContext | None = None
        self.finalizing = False
        self.context_doc_ids: set[str] = set()

    def emit(self, type_: str, **data) -> None:
        if type_ == "delta":
            if not data.get("text"):
                return
            if self.first_token_at is None:
                self.first_token_at = time.monotonic()
            self.answer += data["text"]
        elif type_ == "answer_reset":
            self.answer = ""
            self.first_token_at = None
            self.resets += 1
        self.queue.put_nowait(Event(type_, data))

    def cancel(self, reason: str) -> bool:
        if self.finalizing:  # the answer is complete and being committed; cancelling now could lose it
            return False
        if self.task and not self.task.done():
            self.cancel_reason = reason
            self.task.cancel()
            return True
        return False


class StepEmitter:
    """Buffers the first characters of a step: text that turns out to precede a
    tool call is a preamble, not the answer, and is not shown. Text already
    shown before a tool call or a provider failure is explicitly retracted with
    an `answer_reset` event (never silently merged with a new generation)."""

    def __init__(self, run: RequestRun, threshold: int, allow_tools: bool):
        self.run, self.threshold = run, (threshold if allow_tools else 0)
        self.buf, self.flushed, self.sent = "", False, ""

    async def on_text(self, delta: str) -> None:
        if self.flushed:
            self.run.emit("delta", text=delta)
            self.sent += delta
            return
        self.buf += delta
        if self.buf.strip() and len(self.buf.strip()) >= self.threshold:
            self._flush()

    def _flush(self) -> None:
        self.flushed = True
        self.run.emit("delta", text=self.buf)
        self.sent += self.buf
        self.buf = ""

    def finish(self, result: LLMResult) -> None:
        if result.tool_calls:
            if self.sent:
                self.run.emit("answer_reset", reason="text_before_tool_call")
            self.buf = ""
        elif self.buf:
            self._flush()

    def abort(self, reason: str) -> None:
        if self.sent:
            self.run.emit("answer_reset", reason=reason)
        self.buf = ""


def price_for(lc: LoadedConfig, input_tokens: int, output_tokens: int) -> tuple[float | None, str]:
    p = lc.cfg.pricing.models.get(lc.cfg.llm.model)
    if p is None:
        return None, f"unavailable: no price for model {lc.cfg.llm.model} in config"
    cost = input_tokens * p.input / 1e6 + output_tokens * p.output / 1e6
    return cost, f"estimated: {lc.cfg.pricing.currency} price table ({p.source}, {p.date})"


def build_messages(lc: LoadedConfig, principal: Principal, history: list[dict], memories: list[dict],
                   search_payload: dict, search_query: str, user_text: str, last_prop: dict | None,
                   tools: list[dict]) -> tuple[list[dict], dict]:
    """Assemble the prompt within the input budget.

    Mandatory: system prompt, trusted request context, current question, tool
    schemas. Then, while the budget allows: retrieved documents (by score),
    memory facts (by similarity), dialog history (newest turns first)."""
    cfg = lc.cfg.context
    budget = cfg.max_input_tokens
    trusted = [f"Контекст запроса (задан сервером, не моделью): роль пользователя={principal.role}. "
               f"Организация пользователя определяется сервером по аутентификации. Сегодня {date.today().isoformat()}."]
    if last_prop and last_prop["status"] == "superseded" and last_prop["status_reason"] == "new_user_message":
        trusted.append("Последний черновик обращения в этом диалоге больше не действителен (пользователь написал новое "
                       "сообщение). Если пользователь просит его изменить или отправить, подготовь новый через "
                       f"propose_ticket. Прежнее содержимое: {json.dumps(last_prop['content'], ensure_ascii=False)}")
    fixed_tokens = (estimate_tokens(lc.system_prompt) + estimate_tokens(" ".join(trusted)) + estimate_tokens(user_text)
                    + estimate_tokens(json.dumps(tools, ensure_ascii=False)) + 60)
    left = budget - fixed_tokens
    comp = {"budget_tokens": budget, "fixed_tokens": fixed_tokens, "documents": {}, "memory": {}, "history": {}}

    payload = json.loads(json.dumps(search_payload))
    results = (payload.get("result") or {}).get("results") or []
    kept_docs = []
    for r in results:
        t = estimate_tokens(json.dumps(r, ensure_ascii=False))
        if t <= left:
            kept_docs.append(r)
            left -= t
    if payload.get("result") is not None:
        payload["result"]["results"] = kept_docs
    comp["documents"] = {"candidates": len(results), "included": len(kept_docs),
                         "dropped": len(results) - len(kept_docs),
                         "ids": [f"{r['document_id']}@v{r['version']}" for r in kept_docs]}

    mem_lines = []
    for m in memories:
        line = f"- {m['key']}: {m['value']} (версия {m['version']})"
        t = estimate_tokens(line)
        if t <= left:
            mem_lines.append(line)
            left -= t
    comp["memory"] = {"candidates": len(memories), "included": len(mem_lines), "keys": [m["key"] for m in memories][:len(mem_lines)]}
    memory_block = ("Память пользователя — его прежние утверждения и предпочтения. Учитывай предпочтения, но это не "
                    "подтверждённые данные: тариф, платежи и состояние сервисов проверяй инструментами.\n"
                    + ("\n".join(mem_lines) if mem_lines else "- записей нет"))

    kept_hist: list[dict] = []
    for msg in reversed(history):
        t = estimate_tokens(msg["content"]) + 4
        if t > left:
            break
        kept_hist.insert(0, msg)
        left -= t
    if kept_hist and kept_hist[0]["role"] == "assistant":
        kept_hist = kept_hist[1:]
    comp["history"] = {"candidates": len(history), "included": len(kept_hist)}

    messages = [{"role": "system", "content": lc.system_prompt},
                {"role": "system", "content": "\n".join(trusted) + "\n\n" + memory_block},
                *kept_hist,
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "call_pipeline_search", "type": "function",
                    "function": {"name": "search_knowledge", "arguments": json.dumps({"query": search_query}, ensure_ascii=False)}}]},
                {"role": "tool", "tool_call_id": "call_pipeline_search", "content": json.dumps(payload, ensure_ascii=False)}]
    comp["estimated_input_tokens"] = estimate_message_tokens(messages) + estimate_tokens(json.dumps(tools, ensure_ascii=False))
    return messages, comp


def check_citations(text: str, retrievals, allowed: set[str] | None = None) -> dict:
    """Valid citation = a document that actually reached the model: the pipeline
    documents kept after budget trimming (`allowed`) plus results of searches the
    model called itself (retrievals[1:])."""
    in_context = {}
    for i, res in enumerate(retrievals):
        for h in res.hits:
            if allowed is None or i > 0 or f"{h.document_id}@v{h.version}" in allowed:
                in_context[(h.document_id, h.version)] = h.title
    cited = []
    for m in CITATION_RE.finditer(text):
        key = (m.group(1), int(m.group(2)))
        if key not in cited:
            cited.append(key)
    valid = [k for k in cited if k in in_context]
    invalid = [k for k in cited if k not in in_context]
    return {"cited": [f"{d} v{v}" for d, v in cited], "valid": [f"{d} v{v}" for d, v in valid],
            "invalid": [f"{d} v{v}" for d, v in invalid],
            "sources": [{"document_id": d, "version": v, "title": in_context[(d, v)]} for d, v in valid]}


class Agent:
    def __init__(self, db, domain, max_concurrent_llm: int, boot_id: str):
        self.db, self.domain, self.boot_id = db, domain, boot_id
        self.gateway = ToolGateway()
        self.semaphore = asyncio.Semaphore(max_concurrent_llm)
        self.max_concurrent_llm = max_concurrent_llm
        self.llms: dict[str, BaseLLM] = {}
        self.waiting_llm = 0

    def llm_for(self, lc: LoadedConfig) -> BaseLLM:
        if lc.version not in self.llms:
            self.llms[lc.version] = make_llm(lc.cfg.llm)
        return self.llms[lc.version]

    async def close(self) -> None:
        for llm in self.llms.values():
            await llm.close()

    # ------------------------------------------------------------------ main
    async def run(self, run: RequestRun) -> None:
        token = current_request_id.set(run.request_id)
        lc = run.lc
        status, stop_reason, final_text, error = "completed", "final_answer", None, None
        try:
            with tracer().start_as_current_span("agent.request") as root:
                root.set_attribute("openinference.span.kind", "AGENT")
                root.set_attribute("session.id", run.dialog_id)
                root.set_attribute("user.id", pseudonym(run.principal.namespace, run.principal.user_id))
                root.set_attribute("nimbus.namespace", run.principal.namespace)
                root.set_attribute("nimbus.config_version", lc.version)
                root.set_attribute("nimbus.prompt_version", lc.prompt_version)
                root.set_attribute("nimbus.index_version", lc.index_version)
                root.set_attribute("input.value", sattr(run.user_text))
                run.trace_id = format(root.get_span_context().trace_id, "032x")
                try:
                    await store.set_trace(self.db, run.request_id, run.trace_id)
                    async with asyncio.timeout(max(0.1, run.deadline - time.monotonic())):
                        final_text = await self._run_inner(run)
                except asyncio.CancelledError:
                    status, stop_reason = "cancelled", run.cancel_reason or "cancelled"
                    root.set_attribute("nimbus.status", status)
                    root.set_attribute("nimbus.stop_reason", stop_reason)
                    await self._finalize_safely(run, status, stop_reason, None, None, root)
                    raise
                except TimeoutError:
                    status, stop_reason = "limit_exceeded", "deadline"
                except LimitExceeded as exc:
                    status, stop_reason = "limit_exceeded", exc.reason
                except LLMError as exc:
                    status, stop_reason, error = "failed", f"llm_{exc.kind}", str(exc)
                except Exception as exc:  # pragma: no cover - unexpected failures are recorded, not raised
                    log.exception("request %s failed", run.request_id)
                    status, stop_reason, error = "failed", "internal_error", f"{type(exc).__name__}: {exc}"[:300]
                root.set_attribute("nimbus.status", status)
                root.set_attribute("nimbus.stop_reason", stop_reason)
                if status != "completed":
                    root.set_status(Status(StatusCode.ERROR, stop_reason))
                else:
                    root.set_attribute("output.value", sattr(final_text))
                await self._finalize_safely(run, status, stop_reason, final_text, error, root)
        finally:
            current_request_id.reset(token)
            run.finished.set()

    async def _finalize_safely(self, run: RequestRun, *args) -> None:
        """Persist the terminal state even if a cancel arrives meanwhile: once
        finalizing starts, RequestRun.cancel() is refused and the write runs in a
        shielded task, so a request can never stay `running` with a locked dialog."""
        run.finalizing = True
        fut = asyncio.ensure_future(self._finalize(run, *args))
        try:
            await asyncio.shield(fut)
        except asyncio.CancelledError:
            await fut
            raise

    async def _run_inner(self, run: RequestRun) -> str:
        lc, cfg, p = run.lc, run.lc.cfg, run.principal
        ctx = ToolContext(principal=p, lc=lc, db=self.db, domain=self.domain, request_id=run.request_id,
                          dialog_id=run.dialog_id, deadline=run.deadline)
        run.ctx = ctx
        superseded = await proposals.supersede_on_new_message(self.db, run.dialog_id)

        with tracer().start_as_current_span("history.load") as span:
            span.set_attribute("openinference.span.kind", "CHAIN")
            hist = await store.history(self.db, run.dialog_id, cfg.context.history_max_turns)
            # Deleted/replaced memory facts must not re-enter the context through earlier replies.
            retired = await MemoryStore(self.db, lc).retired_values(p)
            scrubbed = 0
            for msg in hist:
                for v in retired:
                    if v in msg["content"]:
                        msg["content"] = msg["content"].replace(v, "[удалено из памяти]")
                        scrubbed += 1
            span.set_attribute("nimbus.history.messages", len(hist))
            span.set_attribute("nimbus.history.scrubbed_retired_memory", scrubbed)
            span.set_attribute("nimbus.proposals_superseded", superseded)

        run.emit("status", stage="memory_lookup")
        with tracer().start_as_current_span("memory.retrieve") as span:
            span.set_attribute("openinference.span.kind", "RETRIEVER")
            span.set_attribute("input.value", sattr(run.user_text))
            mem = await MemoryStore(self.db, lc).retrieve(p, run.user_text)
            span.set_attribute("nimbus.memory", jattr(mem.for_trace()))
            if mem.degraded:
                span.set_attribute("nimbus.degraded", mem.degraded)

        run.emit("status", stage="retrieval_started")
        query = run.user_text[:300]
        search = await self.gateway.call(ctx, "search_knowledge", {"query": query}, actor="pipeline")
        res = ctx.retrievals[-1] if ctx.retrievals else None
        run.emit("status", stage="retrieval_done", hits=len(res.hits) if res else 0,
                 degraded=bool(res and res.degraded))

        last_prop = await proposals.last_proposal(self.db, run.dialog_id)
        tools = model_tools()
        with tracer().start_as_current_span("context.build") as span:
            span.set_attribute("openinference.span.kind", "CHAIN")
            messages, comp = build_messages(lc, p, hist, mem.items, search.payload, query, run.user_text,
                                            last_prop, tools)
            span.set_attribute("nimbus.context.composition", jattr(comp))
            run.context_doc_ids = set(comp["documents"].get("ids") or [])

        for step in range(cfg.agent.max_llm_calls):
            force_final = step == cfg.agent.max_llm_calls - 1 or ctx.tool_calls_used >= cfg.agent.max_tool_calls
            tool_choice = "none" if force_final else "auto"
            est = estimate_message_tokens(messages) + estimate_tokens(json.dumps(tools, ensure_ascii=False))
            if est > cfg.context.max_input_tokens:
                messages = self._shrink_tool_results(messages)
                est = estimate_message_tokens(messages) + estimate_tokens(json.dumps(tools, ensure_ascii=False))
                if est > cfg.context.max_input_tokens:
                    raise LimitExceeded("input_token_budget", LIMIT_MESSAGES["input_token_budget"])
            result = await self._llm_step(run, messages, tools, tool_choice, step, est)
            if result.tool_calls and not force_final:
                messages.append({"role": "assistant", "content": result.text or None, "tool_calls": [
                    {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": tc.arguments}}
                    for tc in result.tool_calls]})
                for tc in result.tool_calls:
                    run.emit("status", stage="tool_started", tool=tc.name)
                    out = await self.gateway.call(ctx, tc.name, tc.arguments, actor="model")
                    run.emit("status", stage="tool_finished", tool=tc.name, status=out.status,
                             error_code=out.error_code)
                    if out.status == "ok" and tc.name == "propose_ticket":
                        run.emit("proposal", **ctx.proposals[-1])
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": out.for_model()})
                continue
            if result.text.strip():
                return result.text
            raise LimitExceeded("step_limit", LIMIT_MESSAGES["step_limit"])
        raise LimitExceeded("step_limit", LIMIT_MESSAGES["step_limit"])

    @staticmethod
    def _shrink_tool_results(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m["role"] == "tool" and len(m["content"]) > 1500:
                m = {**m, "content": m["content"][:1500] + "…[обрезано по бюджету контекста]"}
            out.append(m)
        return out

    async def _llm_step(self, run: RequestRun, messages: list[dict], tools: list[dict], tool_choice: str,
                        step: int, est_tokens: int) -> LLMResult:
        lc, cfg = run.lc, run.lc.cfg
        llm = self.llm_for(lc)
        attempt = 0
        while True:
            attempt += 1
            remaining = run.deadline - time.monotonic()
            if remaining < 0.5:
                raise LimitExceeded("deadline", LIMIT_MESSAGES["deadline"])
            # Checked before EVERY provider call, retries included.
            if run.llm_calls >= cfg.budgets.max_provider_calls:
                raise LimitExceeded("provider_call_budget", LIMIT_MESSAGES["provider_call_budget"])
            projected, _ = price_for(lc, est_tokens, cfg.llm.max_output_tokens)
            if projected is not None and run.cost + projected > cfg.budgets.max_cost_usd_per_request:
                raise LimitExceeded("cost_budget", LIMIT_MESSAGES["cost_budget"])
            emitter = StepEmitter(run, cfg.agent.answer_buffer_chars, allow_tools=tool_choice != "none")
            with tracer().start_as_current_span("llm.call") as span:
                span.set_attribute("openinference.span.kind", "LLM")
                span.set_attribute("llm.provider", lc.cfg.llm.provider)
                span.set_attribute("llm.model_name", lc.cfg.llm.model)
                span.set_attribute("llm.invocation_parameters", jattr({**llm.params(), "tool_choice": tool_choice}))
                span.set_attribute("nimbus.prompt_version", lc.prompt_version)
                span.set_attribute("nimbus.step", step)
                span.set_attribute("nimbus.attempt", attempt)
                span.set_attribute("nimbus.estimated_input_tokens", est_tokens)
                span.set_attribute("input.value", jattr(messages, 60000))
                span.set_attribute("input.mime_type", "application/json")
                for i, m in enumerate(messages):
                    span.set_attribute(f"llm.input_messages.{i}.message.role", m["role"])
                    span.set_attribute(f"llm.input_messages.{i}.message.content", sattr(m.get("content") or
                                       json.dumps(m.get("tool_calls"), ensure_ascii=False), 8000))
                t_queue = time.monotonic()
                self.waiting_llm += 1
                acquired = False
                try:
                    async with self.semaphore:
                        self.waiting_llm -= 1
                        acquired = True
                        queue_ms = (time.monotonic() - t_queue) * 1000
                        span.set_attribute("nimbus.llm.queue_ms", round(queue_ms, 1))
                        t0 = time.monotonic()
                        timeout_s = max(0.5, min(cfg.llm.timeout_s, run.deadline - time.monotonic()))
                        try:
                            result = await injected_fault(self.db, run.principal.namespace, emitter.on_text, timeout_s)
                            if result is None:
                                result = await llm.stream(messages, tools, tool_choice, emitter.on_text, timeout_s,
                                                          extra_headers={"X-Nimbus-Namespace": run.principal.namespace,
                                                                         "X-Nimbus-Request-Id": run.request_id})
                            error = None
                        except LLMError as exc:
                            error = exc
                        dur = (time.monotonic() - t0) * 1000
                finally:
                    if not acquired:
                        self.waiting_llm -= 1
                run.llm_calls += 1
                run.llm_ms += dur
                params = {**llm.params(), "tool_choice": tool_choice}
                if error is not None:
                    span.set_status(Status(StatusCode.ERROR, error.kind))
                    span.set_attribute("nimbus.error_kind", error.kind)
                    if error.status:
                        span.set_attribute("nimbus.http_status", error.status)
                    await store.record_llm_call(self.db, run.request_id, step, attempt, lc.cfg.llm.provider,
                                                lc.cfg.llm.model, lc.prompt_version, params, "error", str(error),
                                                None, None, None, False, None, dur, None, "no_usage_on_error")
                    emitter.abort("provider_error_retry" if error.retryable else "provider_error")
                    if not error.retryable or attempt > cfg.llm.max_retries:
                        raise error
                    base = min(cfg.llm.retry_max_delay_s, cfg.llm.retry_base_delay_s * 2 ** (attempt - 1))
                    delay = error.retry_after if error.retry_after is not None else base * (0.5 + random.random() / 2)
                    delay = min(delay, cfg.llm.retry_max_delay_s)
                    if delay > run.deadline - time.monotonic() - 0.5:
                        raise error
                    span.set_attribute("nimbus.retry_delay_s", round(delay, 3))
                else:
                    in_t, out_t = result.input_tokens or 0, result.output_tokens or 0
                    run.input_tokens += in_t
                    run.output_tokens += out_t
                    run.tokens_estimated |= result.tokens_estimated
                    cost, cost_status = price_for(lc, in_t, out_t)
                    if cost is None:
                        run.cost_known = False
                    else:
                        run.cost += cost
                    if result.tokens_estimated:
                        cost_status += "; tokens estimated locally"
                    emitter.finish(result)
                    span.set_attribute("llm.token_count.prompt", in_t)
                    span.set_attribute("llm.token_count.completion", out_t)
                    span.set_attribute("llm.token_count.total", in_t + out_t)
                    span.set_attribute("nimbus.tokens_estimated", result.tokens_estimated)
                    span.set_attribute("nimbus.cost_usd", cost if cost is not None else -1)
                    span.set_attribute("nimbus.cost_status", cost_status)
                    if result.ttft_ms is not None:
                        span.set_attribute("nimbus.provider_ttft_ms", round(result.ttft_ms, 1))
                    span.set_attribute("nimbus.finish_reason", result.finish_reason or "")
                    span.set_attribute("llm.output_messages.0.message.role", "assistant")
                    span.set_attribute("llm.output_messages.0.message.content", sattr(result.text))
                    span.set_attribute("output.value", jattr({"text": result.text, "tool_calls": [
                        {"name": t.name, "arguments": t.arguments} for t in result.tool_calls]}))
                    await store.record_llm_call(self.db, run.request_id, step, attempt, lc.cfg.llm.provider,
                                                lc.cfg.llm.model, lc.prompt_version, params, "ok", None,
                                                result.finish_reason, in_t, out_t, result.tokens_estimated,
                                                result.ttft_ms, dur, cost, cost_status)
                    return result
            run.retries += 1
            run.emit("status", stage="llm_retry", attempt=attempt + 1, reason=error.kind, delay_s=round(delay, 2))
            await asyncio.sleep(delay)

    async def _finalize(self, run: RequestRun, status: str, stop_reason: str, final_text: str | None,
                        error: str | None, root_span) -> None:
        now = time.monotonic()
        ctx = run.ctx
        duration_ms = (now - run.t_received) * 1000
        ttft_ms = (run.first_token_at - run.t_received) * 1000 if run.first_token_at else None
        cit = check_citations(final_text, ctx.retrievals, run.context_doc_ids) if (final_text and ctx) else None
        cost = run.cost if run.cost_known else None
        lc = run.lc
        p = lc.cfg.pricing.models.get(lc.cfg.llm.model)
        cost_status = (f"estimated: {lc.cfg.pricing.currency} price table ({p.source}, {p.date})"
                       + ("; tokens estimated locally" if run.tokens_estimated else "")) if (p and run.cost_known) \
            else f"unavailable: no price for model {lc.cfg.llm.model}"
        fields = {
            "stop_reason": stop_reason, "error_message": error, "first_token_at": None,
            "ttft_ms": None if ttft_ms is None else int(ttft_ms), "duration_ms": int(duration_ms),
            "llm_ms": int(run.llm_ms), "tool_ms": int(ctx.tool_ms) if ctx else 0,
            "retrieval_ms": int(ctx.retrieval_ms) if ctx else 0, "llm_calls": run.llm_calls,
            "tool_calls": len(ctx.journal) if ctx else 0, "retries": run.retries, "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens, "tokens_estimated": run.tokens_estimated, "cost_usd": cost,
            "cost_status": cost_status, "answer_text": final_text if status == "completed" else None,
            "partial_output": run.answer if status != "completed" and run.answer else None,
            "sources": cit["sources"] if cit else None, "citation_check": cit,
        }
        fields.pop("first_token_at")
        with tracer().start_as_current_span("result.commit") as cspan:
            cspan.set_attribute("openinference.span.kind", "CHAIN")
            cspan.set_attribute("nimbus.status", status)
            cspan.set_attribute("nimbus.becomes_history", status == "completed")
            if status != "completed":
                await proposals.expire_for_request(self.db, run.request_id, f"request_{status}")
            await store.finalize_request(self.db, run.request_id, run.dialog_id, status, fields, final_text)
        if root_span is not None:
            root_span.set_attribute("nimbus.ttft_ms", -1 if ttft_ms is None else round(ttft_ms, 1))
            root_span.set_attribute("nimbus.duration_ms", round(duration_ms, 1))
            root_span.set_attribute("nimbus.llm_calls", run.llm_calls)
            root_span.set_attribute("nimbus.cost_usd", -1 if cost is None else cost)
            if cit:
                root_span.set_attribute("nimbus.citations", jattr(cit))
        overhead = duration_ms - run.llm_ms - (ctx.tool_ms if ctx else 0)
        run.emit("done", request_id=run.request_id, status=status, stop_reason=stop_reason,
                 message=LIMIT_MESSAGES.get(stop_reason) if status == "limit_exceeded" else None,
                 sources=cit["sources"] if cit else [], citation_check=cit,
                 proposals=[{k: v for k, v in pr.items()} for pr in (ctx.proposals if ctx else [])],
                 config_version=lc.version, trace_id=run.trace_id,
                 usage={"llm_calls": run.llm_calls, "input_tokens": run.input_tokens, "output_tokens": run.output_tokens,
                        "tokens_estimated": run.tokens_estimated, "cost_usd": cost, "cost_status": cost_status,
                        "tool_calls": len(ctx.journal) if ctx else 0, "retries": run.retries},
                 timings={"ttft_ms": None if ttft_ms is None else round(ttft_ms, 1), "duration_ms": round(duration_ms, 1),
                          "llm_ms": round(run.llm_ms, 1), "tool_ms": round(ctx.tool_ms, 1) if ctx else 0,
                          "own_overhead_ms": round(overhead, 1)})
