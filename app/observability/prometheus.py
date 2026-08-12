"""M4-2 低基数 Prometheus 指标注册与记录。"""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    REGISTRY,
    generate_latest,
)

from app.observability.models import TraceSpanRecord, TraceStatusCode
from app.observability.performance import TaskPerformanceRecord


class PrometheusMetrics:
    def __init__(self, registry: CollectorRegistry = REGISTRY) -> None:
        self.registry = registry
        self.tasks = Counter(
            "deepresearch_tasks",
            "Completed research tasks by outcome and model.",
            ["status", "provider", "model"],
            registry=registry,
        )
        self.active_tasks = Gauge(
            "deepresearch_active_tasks",
            "Research tasks currently executing in this process.",
            registry=registry,
        )
        self.task_duration = Histogram(
            "deepresearch_task_duration_seconds",
            "End-to-end task execution latency.",
            ["status"],
            buckets=(1, 2.5, 5, 10, 30, 60, 120, 300, 600, 1_200),
            registry=registry,
        )
        self.queue_wait = Histogram(
            "deepresearch_task_queue_wait_seconds",
            "Time from task creation until execution starts.",
            buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
            registry=registry,
        )
        self.tokens = Counter(
            "deepresearch_model_tokens",
            "Model tokens by direction; recorded once per completed task.",
            ["provider", "model", "direction"],
            registry=registry,
        )
        self.cost = Counter(
            "deepresearch_model_estimated_cost_usd",
            "Estimated model cost in USD when pricing is configured.",
            ["provider", "model"],
            registry=registry,
        )
        self.cost_observations = Counter(
            "deepresearch_cost_observations",
            "Completed tasks split by known or unknown cost.",
            ["availability"],
            registry=registry,
        )
        self.operations = Counter(
            "deepresearch_operations",
            "Completed traced operations by type and status.",
            ["operation_type", "status"],
            registry=registry,
        )
        self.operation_duration = Histogram(
            "deepresearch_operation_duration_seconds",
            "OpenTelemetry Span duration by operation type.",
            ["operation_type", "status"],
            buckets=(
                0.005,
                0.01,
                0.025,
                0.05,
                0.1,
                0.25,
                0.5,
                1,
                2.5,
                5,
                10,
                30,
                60,
                120,
                300,
            ),
            registry=registry,
        )
        self.tool_calls = Counter(
            "deepresearch_tool_calls",
            "Completed Agent tool calls.",
            ["tool"],
            registry=registry,
        )
        self.tool_errors = Counter(
            "deepresearch_tool_errors",
            "Failed Agent tool calls.",
            ["tool"],
            registry=registry,
        )

    def task_started(self) -> None:
        self.active_tasks.inc()

    def task_finished(self) -> None:
        self.active_tasks.dec()

    def record_task(self, item: TaskPerformanceRecord) -> None:
        labels = {
            "status": item.status.value,
            "provider": item.provider,
            "model": item.model,
        }
        self.tasks.labels(**labels).inc()
        self.task_duration.labels(status=item.status.value).observe(
            item.duration_seconds
        )
        self.queue_wait.observe(item.queue_wait_seconds)
        self.tokens.labels(
            provider=item.provider,
            model=item.model,
            direction="input",
        ).inc(item.token_usage.input_tokens)
        self.tokens.labels(
            provider=item.provider,
            model=item.model,
            direction="output",
        ).inc(item.token_usage.output_tokens)
        if item.estimated_cost is None:
            self.cost_observations.labels(availability="unknown").inc()
        else:
            self.cost.labels(provider=item.provider, model=item.model).inc(
                item.estimated_cost
            )
            self.cost_observations.labels(availability="known").inc()

    def record_span(self, span: TraceSpanRecord) -> None:
        operation_type = str(span.attributes.get("operation.type", "other"))
        status = span.status_code.value
        self.operations.labels(operation_type=operation_type, status=status).inc()
        self.operation_duration.labels(
            operation_type=operation_type,
            status=status,
        ).observe(span.duration_ms / 1_000)
        if operation_type == "tool":
            tool_name = str(span.attributes.get("tool.name", "unknown"))
            self.tool_calls.labels(tool=tool_name).inc()
            if span.status_code == TraceStatusCode.ERROR:
                self.tool_errors.labels(tool=tool_name).inc()

    def render(self) -> tuple[bytes, str]:
        return generate_latest(self.registry), CONTENT_TYPE_LATEST


prometheus_metrics = PrometheusMetrics()
