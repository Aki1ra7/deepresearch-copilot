"""M4-1 OpenTelemetry Span 的持久化模型和任务调用树。"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class TraceStatusCode(StrEnum):
    UNSET = "unset"
    OK = "ok"
    ERROR = "error"


class TaskTraceStatus(StrEnum):
    NO_DATA = "no_data"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class TraceSpanEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    occurred_at: datetime
    attributes: dict[str, JsonValue] = Field(default_factory=dict)


class TraceSpanRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    span_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    parent_span_id: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{16}$",
    )
    task_id: str = Field(min_length=1, max_length=64)
    thread_id: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    kind: str = Field(min_length=1, max_length=32)
    status_code: TraceStatusCode
    status_message: str | None = Field(default=None, max_length=1_000)
    started_at: datetime
    ended_at: datetime
    duration_ms: float = Field(ge=0)
    attributes: dict[str, JsonValue] = Field(default_factory=dict)
    events: list[TraceSpanEvent] = Field(default_factory=list)


class TraceTreeNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    span: TraceSpanRecord
    children: list["TraceTreeNode"] = Field(default_factory=list)


class TaskTraceReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    status: TaskTraceStatus
    trace_ids: list[str]
    span_count: int = Field(ge=0)
    error_span_count: int = Field(ge=0)
    total_duration_ms: float | None = Field(default=None, ge=0)
    operation_counts: dict[str, int]
    roots: list[TraceTreeNode]
    generated_at: datetime


def build_task_trace_report(
    task_id: str,
    spans: list[TraceSpanRecord],
) -> TaskTraceReport:
    """把按开始时间排序的扁平 Span 转成稳定的父子调用树。"""

    ordered = sorted(spans, key=lambda item: (item.started_at, item.span_id))
    nodes = {item.span_id: TraceTreeNode(span=item) for item in ordered}
    roots: list[TraceTreeNode] = []
    for item in ordered:
        node = nodes[item.span_id]
        parent = nodes.get(item.parent_span_id or "")
        if parent is None or parent.span.trace_id != item.trace_id:
            roots.append(node)
        else:
            parent.children.append(node)

    task_roots = [
        item for item in ordered if item.attributes.get("operation.type") == "task"
    ]
    if not ordered:
        status = TaskTraceStatus.NO_DATA
    elif task_roots:
        status = TaskTraceStatus.COMPLETED
    else:
        status = TaskTraceStatus.IN_PROGRESS

    operation_counts = Counter(
        str(item.attributes.get("operation.type", "other")) for item in ordered
    )
    total_duration_ms = (
        max(item.duration_ms for item in task_roots) if task_roots else None
    )
    return TaskTraceReport(
        task_id=task_id,
        status=status,
        trace_ids=sorted({item.trace_id for item in ordered}),
        span_count=len(ordered),
        error_span_count=sum(
            item.status_code == TraceStatusCode.ERROR for item in ordered
        ),
        total_duration_ms=total_duration_ms,
        operation_counts=dict(sorted(operation_counts.items())),
        roots=roots,
        generated_at=datetime.now(timezone.utc),
    )
