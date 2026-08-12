from datetime import datetime, timedelta, timezone

from prometheus_client import CollectorRegistry

from app.evaluation.results import (
    EvaluationExecutionStatus,
    PricingSnapshot,
    RuntimeMetricsArtifact,
    TokenUsage,
)
from app.observability import (
    PrometheusMetrics,
    TraceSpanRecord,
    build_task_performance,
    summarize_performance,
)


TASK_ID = "00000000-0000-0000-0000-000000000051"


def _runtime(*, cost: float | None) -> RuntimeMetricsArtifact:
    now = datetime.now(timezone.utc)
    return RuntimeMetricsArtifact(
        task_id=TASK_ID,
        status=EvaluationExecutionStatus.SUCCEEDED,
        started_at=now - timedelta(seconds=10),
        completed_at=now,
        duration_seconds=10,
        provider="deepseek",
        model="test-model",
        token_usage=TokenUsage(
            input_tokens=100,
            output_tokens=40,
            total_tokens=140,
        ),
        model_call_count=2,
        tool_call_counts={"execute_sql_query": 2},
        assistant_call_counts={"database_query_agent": 1},
        pricing=PricingSnapshot(
            input_cost_per_million_tokens=1 if cost is not None else None,
            output_cost_per_million_tokens=2 if cost is not None else None,
        ),
        estimated_cost=cost,
    )


def _span(
    *,
    span_id: str,
    operation_type: str,
    duration_ms: float,
    status: str = "ok",
    tool_name: str | None = None,
) -> TraceSpanRecord:
    started_at = datetime.now(timezone.utc)
    attributes = {"operation.type": operation_type}
    if tool_name:
        attributes["tool.name"] = tool_name
    return TraceSpanRecord(
        trace_id="a" * 32,
        span_id=span_id,
        task_id=TASK_ID,
        thread_id="metrics-thread",
        name=f"{operation_type}.test",
        kind="client",
        status_code=status,
        started_at=started_at,
        ended_at=started_at + timedelta(milliseconds=duration_ms),
        duration_ms=duration_ms,
        attributes=attributes,
    )


def test_task_performance_aggregates_span_latency_and_tool_errors() -> None:
    performance = build_task_performance(
        runtime=_runtime(cost=0.00018),
        queue_wait_seconds=0.25,
        spans=[
            _span(
                span_id="1" * 16,
                operation_type="model",
                duration_ms=100,
            ),
            _span(
                span_id="2" * 16,
                operation_type="model",
                duration_ms=300,
            ),
            _span(
                span_id="3" * 16,
                operation_type="tool",
                duration_ms=50,
                status="error",
                tool_name="execute_sql_query",
            ),
        ],
    )

    assert performance.queue_wait_seconds == 0.25
    assert performance.model_call_count == 2
    assert performance.operation_metrics["model"].average_duration_ms == 200
    assert performance.operation_metrics["model"].p95_duration_ms == 300
    assert performance.operation_metrics["tool"].error_count == 1
    assert performance.tool_error_counts == {"execute_sql_query": 1}


def test_summary_keeps_unknown_cost_out_of_average_instead_of_zero() -> None:
    first = build_task_performance(
        runtime=_runtime(cost=0.00018),
        queue_wait_seconds=0.1,
        spans=[],
    )
    second = build_task_performance(
        runtime=_runtime(cost=None),
        queue_wait_seconds=0.5,
        spans=[],
    ).model_copy(update={"task_id": "00000000-0000-0000-0000-000000000052"})

    summary = summarize_performance(
        [first, second],
        window_started_at=datetime.now(timezone.utc) - timedelta(hours=24),
    )

    assert summary.task_count == 2
    assert summary.success_rate == 1
    assert summary.total_tokens == 280
    assert summary.total_estimated_cost == 0.00018
    assert summary.average_estimated_cost == 0.00018
    assert summary.cost_coverage_rate == 0.5
    assert summary.p95_queue_wait_seconds == 0.5


def test_prometheus_metrics_use_low_cardinality_labels_without_task_id() -> None:
    registry = CollectorRegistry()
    metrics = PrometheusMetrics(registry)
    performance = build_task_performance(
        runtime=_runtime(cost=None),
        queue_wait_seconds=0.25,
        spans=[],
    )
    tool_span = _span(
        span_id="4" * 16,
        operation_type="tool",
        duration_ms=50,
        status="error",
        tool_name="execute_sql_query",
    )

    metrics.task_started()
    metrics.record_span(tool_span)
    metrics.record_task(performance)
    metrics.task_finished()
    body, content_type = metrics.render()
    text = body.decode("utf-8")

    assert "text/plain" in content_type
    assert 'deepresearch_tasks_total{model="test-model",provider="deepseek",status="succeeded"} 1.0' in text
    assert 'deepresearch_cost_observations_total{availability="unknown"} 1.0' in text
    assert 'deepresearch_tool_errors_total{tool="execute_sql_query"} 1.0' in text
    assert "deepresearch_task_queue_wait_seconds_sum 0.25" in text
    assert TASK_ID not in text
