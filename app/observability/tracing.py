"""OpenTelemetry 初始化、脱敏 Span 导出和 Agent/工具手工插桩。"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from functools import wraps
from threading import Lock
from typing import Any, ParamSpec, Protocol, TypeVar
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from opentelemetry import trace as otel_trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.trace import Span, SpanKind, Status, StatusCode

from app.observability.models import TraceSpanEvent, TraceSpanRecord
from app.api.errors import classify_exception


P = ParamSpec("P")
R = TypeVar("R")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|authorization|password|secret|token)\b\s*[:=]\s*[^\s,;]+"
)
_SECRET_TOKEN = re.compile(r"(?i)\b(?:sk|Bearer)[-_ ][A-Za-z0-9._-]{8,}\b")
_TOOL_ERROR_MARKERS = (
    "失败",
    "异常",
    "错误：",
    "错误:",
    "服务不可用",
)


class SpanRepository(Protocol):
    def save_spans(self, spans: list[TraceSpanRecord]) -> None: ...


class TraceTaskContext:
    def __init__(self, task_id: str, thread_id: str) -> None:
        self.task_id = task_id
        self.thread_id = thread_id


_task_context: ContextVar[TraceTaskContext | None] = ContextVar(
    "otel_task_context",
    default=None,
)


def _redact_text(value: object, *, limit: int = 1_000) -> str:
    text = str(value)
    text = _SECRET_ASSIGNMENT.sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
    text = _SECRET_TOKEN.sub("[REDACTED]", text)
    return text[:limit]


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value[:50]]
    return _redact_text(value)


def _datetime_from_ns(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1_000_000_000, timezone.utc)


def _span_record(span: ReadableSpan) -> TraceSpanRecord | None:
    attributes = dict(span.attributes or {})
    task_id = attributes.get("task.id")
    if not task_id or span.context is None or span.end_time is None:
        return None
    parent_span_id = None
    if span.parent is not None and span.parent.span_id:
        parent_span_id = f"{span.parent.span_id:016x}"
    status_name = span.status.status_code.name.lower()
    events = [
        TraceSpanEvent(
            name=_redact_text(event.name, limit=255),
            occurred_at=_datetime_from_ns(event.timestamp),
            attributes={
                str(key): _json_value(value)
                for key, value in dict(event.attributes or {}).items()
            },
        )
        for event in span.events[:50]
    ]
    return TraceSpanRecord(
        trace_id=f"{span.context.trace_id:032x}",
        span_id=f"{span.context.span_id:016x}",
        parent_span_id=parent_span_id,
        task_id=str(task_id),
        thread_id=(
            str(attributes["thread.id"]) if attributes.get("thread.id") else None
        ),
        name=_redact_text(span.name, limit=255),
        kind=span.kind.name.lower(),
        status_code=status_name,
        status_message=(
            _redact_text(span.status.description)
            if span.status.description
            else None
        ),
        started_at=_datetime_from_ns(span.start_time),
        ended_at=_datetime_from_ns(span.end_time),
        duration_ms=round((span.end_time - span.start_time) / 1_000_000, 3),
        attributes={str(key): _json_value(value) for key, value in attributes.items()},
        events=events,
    )


class RepositorySpanExporter(SpanExporter):
    """将已完成 Span 写入可替换仓储；写入失败不破坏业务任务。"""

    def __init__(self) -> None:
        self._repository: SpanRepository | None = None
        self._lock = Lock()

    def configure(self, repository: SpanRepository | None) -> None:
        with self._lock:
            self._repository = repository

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        with self._lock:
            repository = self._repository
        records = [record for span in spans if (record := _span_record(span))]
        if not records:
            return SpanExportResult.SUCCESS
        from app.observability.prometheus import prometheus_metrics

        for record in records:
            prometheus_metrics.record_span(record)
        if repository is None:
            return SpanExportResult.SUCCESS
        try:
            repository.save_spans(records)
            return SpanExportResult.SUCCESS
        except Exception as error:
            print(f"[Tracing] Span 持久化失败: {_redact_text(error, limit=500)}")
            return SpanExportResult.FAILURE


_exporter = RepositorySpanExporter()
_provider = TracerProvider(
    resource=Resource.create(
        {
            "service.name": os.getenv(
                "OTEL_SERVICE_NAME", "deepresearch-copilot-api"
            ),
            "service.version": "0.1.0",
        }
    )
)
_provider.add_span_processor(SimpleSpanProcessor(_exporter))
tracer = _provider.get_tracer("deepresearch-copilot", "0.1.0")


def configure_trace_exporter(repository: SpanRepository | None) -> None:
    _exporter.configure(repository)


def current_trace_context() -> dict[str, str]:
    """返回可安全发送到前端的 W3C 十六进制 Trace/Span 标识。"""

    context = otel_trace.get_current_span().get_span_context()
    if not context.is_valid:
        return {}
    return {
        "trace_id": f"{context.trace_id:032x}",
        "span_id": f"{context.span_id:016x}",
    }


def _merged_attributes(attributes: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(attributes or {})
    task = _task_context.get()
    if task is not None:
        merged.setdefault("task.id", task.task_id)
        merged.setdefault("thread.id", task.thread_id)
    return {key: _json_value(value) for key, value in merged.items() if value is not None}


def mark_span_error(span: Span, error: BaseException) -> None:
    public_error = classify_exception(error)
    span.set_status(Status(StatusCode.ERROR, public_error.code))
    span.set_attribute("error.type", public_error.code)
    span.set_attribute("error.message", public_error.message)


@contextmanager
def traced_operation(
    name: str,
    *,
    operation_type: str,
    kind: SpanKind = SpanKind.INTERNAL,
    attributes: dict[str, Any] | None = None,
) -> Iterator[Span]:
    merged = _merged_attributes(
        {"operation.type": operation_type, **(attributes or {})}
    )
    with tracer.start_as_current_span(
        name,
        kind=kind,
        attributes=merged,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except asyncio.CancelledError:
            span.set_attribute("operation.cancelled", True)
            raise
        except Exception as error:
            mark_span_error(span, error)
            raise
        else:
            if span.status.status_code == StatusCode.UNSET:
                span.set_status(Status(StatusCode.OK))


@contextmanager
def task_trace(task_id: str, thread_id: str) -> Iterator[Span]:
    context_token: Token[TraceTaskContext | None] = _task_context.set(
        TraceTaskContext(task_id, thread_id)
    )
    try:
        with traced_operation(
            "research.task",
            operation_type="task",
            kind=SpanKind.SERVER,
            attributes={"task.id": task_id, "thread.id": thread_id},
        ) as span:
            yield span
    finally:
        _task_context.reset(context_token)


def traced_tool(
    tool_name: str,
    *,
    category: str,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """不采集函数参数或返回正文的同步工具追踪装饰器。"""

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with traced_operation(
                f"tool.{tool_name}",
                operation_type="tool",
                kind=SpanKind.CLIENT,
                attributes={"tool.name": tool_name, "tool.category": category},
            ) as span:
                result = function(*args, **kwargs)
                if isinstance(result, str) and any(
                    marker in result[:200] for marker in _TOOL_ERROR_MARKERS
                ):
                    span.set_attribute("tool.result.status", "error")
                    span.set_status(Status(StatusCode.ERROR, "tool_returned_error"))
                return result

        return wrapper

    return decorate


def traced_database(
    operation_name: str,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with traced_operation(
                f"db.mysql.{operation_name}",
                operation_type="database",
                kind=SpanKind.CLIENT,
                attributes={
                    "db.system.name": "mysql",
                    "db.operation.name": operation_name,
                },
            ):
                return function(*args, **kwargs)

        return wrapper

    return decorate


class AgentTraceCallbackHandler(BaseCallbackHandler):
    """记录 LangChain 模型耗时和 DeepAgents 子 Agent 调用，不采集消息正文。"""

    def __init__(self) -> None:
        self._spans: dict[UUID, Span] = {}
        self._lock = Lock()

    def _store(self, run_id: UUID, span: Span) -> None:
        with self._lock:
            self._spans[run_id] = span

    def _finish(self, run_id: UUID, error: BaseException | None = None) -> None:
        with self._lock:
            span = self._spans.pop(run_id, None)
        if span is None:
            return
        if error is not None:
            mark_span_error(span, error)
        else:
            span.set_status(Status(StatusCode.OK))
        span.end()

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        del serialized, messages, parent_run_id, tags, kwargs
        model_name = (metadata or {}).get("ls_model_name", "unknown")
        schema_name = (metadata or {}).get("gen_ai.schema.name")
        span = tracer.start_span(
            "gen_ai.chat",
            kind=SpanKind.CLIENT,
            attributes=_merged_attributes(
                {
                    "operation.type": "model",
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": "deepseek",
                    "gen_ai.request.model": model_name,
                    "gen_ai.schema.name": schema_name,
                }
            ),
        )
        self._store(run_id, span)

    def on_llm_end(
        self,
        response: Any,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        del parent_run_id, tags, kwargs
        with self._lock:
            span = self._spans.get(run_id)
        usage = (getattr(response, "llm_output", None) or {}).get(
            "token_usage", {}
        )
        if span is not None and isinstance(usage, dict):
            input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
            output_tokens = usage.get(
                "completion_tokens", usage.get("output_tokens")
            )
            if isinstance(input_tokens, int):
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            if isinstance(output_tokens, int):
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
        self._finish(run_id)

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        del parent_run_id, tags, kwargs
        self._finish(run_id, error)

    def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        del input_str, parent_run_id, tags, metadata, kwargs
        if serialized.get("name") != "task":
            return
        assistant_name = (inputs or {}).get("subagent_type", "unknown")
        span = tracer.start_span(
            "agent.subagent",
            attributes=_merged_attributes(
                {
                    "operation.type": "agent",
                    "agent.name": _redact_text(assistant_name, limit=100),
                }
            ),
        )
        self._store(run_id, span)

    def on_tool_end(
        self,
        output: Any,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        del output, parent_run_id, kwargs
        self._finish(run_id)

    def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        del parent_run_id, kwargs
        self._finish(run_id, error)
