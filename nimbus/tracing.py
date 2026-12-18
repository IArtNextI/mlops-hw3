"""OpenTelemetry tracing.

Spans follow OpenInference conventions (openinference.span.kind, llm.*,
tool.*, retrieval.*) so Phoenix renders LLM/tool/retriever spans natively.
Every span carries `nimbus.request_id`; a copy of each finished span is also
written to the app DB (`spans`) for evaluation checks and file exports.
Secrets never enter spans: values pass through `common.redact`.
"""
from __future__ import annotations

import contextvars
import json
import os
import queue
import threading
import time
from datetime import datetime, timezone

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from nimbus.common import redact, redact_obj

EXPORT_STATS = {"exported_batches": 0, "failed_batches": 0, "last_result": None, "last_error_at": None}
current_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("nimbus_request_id", default=None)
_provider: TracerProvider | None = None
MAX_ATTR = 20000


def tracer():
    return trace.get_tracer("nimbus")


def jattr(obj, limit: int = MAX_ATTR) -> str:
    text = json.dumps(redact_obj(obj), ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…[truncated]"


def sattr(text: str | None, limit: int = MAX_ATTR) -> str:
    text = redact(text or "")
    return text if len(text) <= limit else text[:limit] + "…[truncated]"


class RequestIdProcessor(SpanProcessor):
    """Stamps nimbus.request_id on every span started inside a request."""

    def on_start(self, span, parent_context=None):
        rid = current_request_id.get()
        if rid:
            span.set_attribute("nimbus.request_id", rid)


def _ts(ns: int) -> datetime:
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc)


class DbSpanProcessor(SpanProcessor):
    """Writes finished spans to Postgres from a background thread (batched)."""

    def __init__(self, db_url: str):
        self.db_url = db_url
        self.q: queue.Queue = queue.Queue(maxsize=20000)
        self._stop = threading.Event()
        self.t = threading.Thread(target=self._loop, name="span-db-writer", daemon=True)
        self.t.start()

    def on_end(self, span: ReadableSpan) -> None:
        attrs = dict(span.attributes or {})
        ctx = span.get_span_context()
        row = (
            format(ctx.span_id, "016x"), format(ctx.trace_id, "032x"),
            format(span.parent.span_id, "016x") if span.parent else None,
            attrs.get("nimbus.request_id"), span.name, attrs.get("openinference.span.kind"),
            span.status.status_code.name, _ts(span.start_time), _ts(span.end_time),
            (span.end_time - span.start_time) / 1e6,
            json.dumps(attrs, ensure_ascii=False, default=str),
            json.dumps([{"name": e.name, "time": _ts(e.timestamp).isoformat(), "attributes": dict(e.attributes or {})}
                        for e in span.events], ensure_ascii=False, default=str),
        )
        try:
            self.q.put_nowait(row)
        except queue.Full:  # pragma: no cover - never block the request path
            pass

    def _loop(self) -> None:
        import psycopg

        conn = None
        while not self._stop.is_set() or not self.q.empty():
            batch = []
            try:
                batch.append(self.q.get(timeout=0.3))
                while len(batch) < 200:
                    batch.append(self.q.get_nowait())
            except queue.Empty:
                pass
            if not batch:
                continue
            for _ in range(3):
                try:
                    if conn is None or conn.closed:
                        conn = psycopg.connect(self.db_url, autocommit=True)
                    with conn.cursor() as cur:
                        cur.executemany(
                            "INSERT INTO spans(span_id,trace_id,parent_span_id,request_id,name,kind,status,start_time,"
                            "end_time,duration_ms,attributes,events) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                            " ON CONFLICT DO NOTHING", batch)
                    break
                except Exception:
                    conn = None
                    time.sleep(0.5)

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        deadline = time.time() + timeout_millis / 1000
        while not self.q.empty() and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        return True

    def shutdown(self) -> None:
        self.force_flush(5000)
        self._stop.set()


def setup_tracing(service_name: str, db_url: str | None) -> TracerProvider:
    global _provider
    if _provider is not None:
        return _provider
    provider = TracerProvider(resource=Resource.create({
        "service.name": service_name, "openinference.project.name": os.environ.get("PHOENIX_PROJECT", "nimbusdesk")}))
    provider.add_span_processor(RequestIdProcessor())
    endpoint = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT")
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import SpanExportResult

        class TrackingExporter(OTLPSpanExporter):
            """Records whether the viewer actually accepts spans (shown in /health)."""

            def export(self, spans):
                result = super().export(spans)
                ok = result == SpanExportResult.SUCCESS
                EXPORT_STATS["exported_batches" if ok else "failed_batches"] += 1
                EXPORT_STATS["last_result"] = "success" if ok else "failure"
                if not ok:
                    EXPORT_STATS["last_error_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                return result

        provider.add_span_processor(BatchSpanProcessor(TrackingExporter(endpoint=endpoint, timeout=5),
                                                       schedule_delay_millis=1000))
    if db_url:
        provider.add_span_processor(DbSpanProcessor(db_url))
    trace.set_tracer_provider(provider)
    _provider = provider
    return provider


def flush() -> None:
    if _provider is not None:
        _provider.force_flush(10000)
