"""M4-2 任务级成本、延迟、工具错误和历史汇总契约。"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from app.evaluation.results import (
    EvaluationExecutionStatus,
    PricingSnapshot,
    RuntimeMetricsArtifact,
    TokenUsage,
)
from app.observability.models import TraceSpanRecord, TraceStatusCode


class OperationPerformance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    total_duration_ms: float = Field(ge=0)
    average_duration_ms: float = Field(ge=0)
    p95_duration_ms: float = Field(ge=0)
    max_duration_ms: float = Field(ge=0)


class TaskPerformanceRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    task_id: str = Field(min_length=1, max_length=36)
    status: EvaluationExecutionStatus
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=200)
    started_at: datetime
    completed_at: datetime
    queue_wait_seconds: float = Field(ge=0)
    duration_seconds: float = Field(ge=0)
    token_usage: TokenUsage
    model_call_count: int = Field(ge=0)
    tool_call_counts: dict[str, int] = Field(default_factory=dict)
    tool_error_counts: dict[str, int] = Field(default_factory=dict)
    assistant_call_counts: dict[str, int] = Field(default_factory=dict)
    operation_metrics: dict[str, OperationPerformance] = Field(default_factory=dict)
    pricing: PricingSnapshot
    estimated_cost: float | None = Field(default=None, ge=0)
    recorded_at: datetime


class PerformanceSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_started_at: datetime
    generated_at: datetime
    task_count: int = Field(ge=0)
    status_counts: dict[str, int]
    success_rate: float | None = Field(default=None, ge=0, le=1)
    p50_duration_seconds: float | None = Field(default=None, ge=0)
    p95_duration_seconds: float | None = Field(default=None, ge=0)
    p50_queue_wait_seconds: float | None = Field(default=None, ge=0)
    p95_queue_wait_seconds: float | None = Field(default=None, ge=0)
    total_tokens: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    model_call_count: int = Field(ge=0)
    total_estimated_cost: float | None = Field(default=None, ge=0)
    average_estimated_cost: float | None = Field(default=None, ge=0)
    cost_coverage_rate: float | None = Field(default=None, ge=0, le=1)
    tool_call_counts: dict[str, int]
    tool_error_counts: dict[str, int]


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        raise ValueError("percentile values 不能为空")
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return round(ordered[index], 6)


def aggregate_operations(
    spans: list[TraceSpanRecord],
) -> tuple[dict[str, OperationPerformance], dict[str, int]]:
    durations: dict[str, list[float]] = defaultdict(list)
    errors: Counter[str] = Counter()
    tool_errors: Counter[str] = Counter()
    for span in spans:
        operation_type = str(span.attributes.get("operation.type", "other"))
        durations[operation_type].append(span.duration_ms)
        if span.status_code == TraceStatusCode.ERROR:
            errors[operation_type] += 1
            if operation_type == "tool":
                tool_name = str(span.attributes.get("tool.name", "unknown"))
                tool_errors[tool_name] += 1

    operation_metrics = {
        operation_type: OperationPerformance(
            call_count=len(values),
            error_count=errors[operation_type],
            total_duration_ms=round(sum(values), 3),
            average_duration_ms=round(sum(values) / len(values), 3),
            p95_duration_ms=round(_percentile(values, 0.95), 3),
            max_duration_ms=round(max(values), 3),
        )
        for operation_type, values in sorted(durations.items())
    }
    return operation_metrics, dict(sorted(tool_errors.items()))


def build_task_performance(
    *,
    runtime: RuntimeMetricsArtifact,
    queue_wait_seconds: float,
    spans: list[TraceSpanRecord],
) -> TaskPerformanceRecord:
    operations, tool_errors = aggregate_operations(spans)
    traced_model_calls = operations.get(
        "model",
        OperationPerformance(
            call_count=0,
            error_count=0,
            total_duration_ms=0,
            average_duration_ms=0,
            p95_duration_ms=0,
            max_duration_ms=0,
        ),
    ).call_count
    return TaskPerformanceRecord(
        task_id=runtime.task_id,
        status=runtime.status,
        provider=runtime.provider,
        model=runtime.model,
        started_at=runtime.started_at,
        completed_at=runtime.completed_at,
        queue_wait_seconds=round(max(0.0, queue_wait_seconds), 6),
        duration_seconds=runtime.duration_seconds,
        token_usage=runtime.token_usage,
        model_call_count=max(runtime.model_call_count, traced_model_calls),
        tool_call_counts=runtime.tool_call_counts,
        tool_error_counts=tool_errors,
        assistant_call_counts=runtime.assistant_call_counts,
        operation_metrics=operations,
        pricing=runtime.pricing,
        estimated_cost=runtime.estimated_cost,
        recorded_at=datetime.now(timezone.utc),
    )


def summarize_performance(
    records: list[TaskPerformanceRecord],
    *,
    window_started_at: datetime,
) -> PerformanceSummary:
    status_counts = Counter(item.status.value for item in records)
    costs = [item.estimated_cost for item in records if item.estimated_cost is not None]
    tool_calls: Counter[str] = Counter()
    tool_errors: Counter[str] = Counter()
    for item in records:
        tool_calls.update(item.tool_call_counts)
        tool_errors.update(item.tool_error_counts)

    task_count = len(records)
    total_cost = round(sum(costs), 8) if costs else None
    return PerformanceSummary(
        window_started_at=window_started_at,
        generated_at=datetime.now(timezone.utc),
        task_count=task_count,
        status_counts=dict(sorted(status_counts.items())),
        success_rate=(
            round(status_counts[EvaluationExecutionStatus.SUCCEEDED.value] / task_count, 6)
            if task_count
            else None
        ),
        p50_duration_seconds=(
            _percentile([item.duration_seconds for item in records], 0.5)
            if records
            else None
        ),
        p95_duration_seconds=(
            _percentile([item.duration_seconds for item in records], 0.95)
            if records
            else None
        ),
        p50_queue_wait_seconds=(
            _percentile([item.queue_wait_seconds for item in records], 0.5)
            if records
            else None
        ),
        p95_queue_wait_seconds=(
            _percentile([item.queue_wait_seconds for item in records], 0.95)
            if records
            else None
        ),
        total_tokens=sum(item.token_usage.total_tokens for item in records),
        input_tokens=sum(item.token_usage.input_tokens for item in records),
        output_tokens=sum(item.token_usage.output_tokens for item in records),
        model_call_count=sum(item.model_call_count for item in records),
        total_estimated_cost=total_cost,
        average_estimated_cost=(
            round(float(total_cost) / len(costs), 8) if costs else None
        ),
        cost_coverage_rate=(round(len(costs) / task_count, 6) if task_count else None),
        tool_call_counts=dict(sorted(tool_calls.items())),
        tool_error_counts=dict(sorted(tool_errors.items())),
    )


def write_task_performance(
    session_dir: Path,
    performance: TaskPerformanceRecord,
) -> Path:
    session_dir.mkdir(parents=True, exist_ok=True)
    target = session_dir / "performance_metrics.json"
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(performance.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target
