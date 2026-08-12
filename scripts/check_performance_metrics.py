"""真实验证 M4-2 MySQL 性能快照、未知成本语义和 Prometheus 暴露。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from mysql.connector import connect
from prometheus_client import CollectorRegistry

from app.evaluation.results import (
    EvaluationExecutionStatus,
    PricingSnapshot,
    RuntimeMetricsArtifact,
    TokenUsage,
)
from app.observability import (
    MySQLPerformanceRepository,
    MySQLTraceRepository,
    PrometheusMetrics,
    build_task_performance,
    configure_trace_exporter,
    summarize_performance,
    task_trace,
    traced_operation,
)
from app.storage import get_db_config
from app.tasking import MySQLTaskRepository, TaskStatus


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    task_id = str(uuid.uuid4())
    task_repository = MySQLTaskRepository()
    trace_repository = MySQLTraceRepository()
    performance_repository = MySQLPerformanceRepository()
    task_repository.ensure_schema()
    trace_repository.initialize()
    performance_repository.initialize()
    task_repository.create_task(
        task_id=task_id,
        thread_id="m4-2-metrics-smoke",
        query_text="M4-2 性能指标持久化冒烟",
        output_dir=f"output/session_m4-2-metrics-smoke/task_{task_id}",
    )
    task_repository.transition(task_id, TaskStatus.RUNNING)
    task_repository.transition(task_id, TaskStatus.SUCCEEDED)
    configure_trace_exporter(trace_repository)
    try:
        with task_trace(task_id, "m4-2-metrics-smoke"):
            with traced_operation(
                "tool.metrics_smoke",
                operation_type="tool",
                attributes={"tool.name": "metrics_smoke"},
            ):
                pass
        now = datetime.now(timezone.utc)
        runtime = RuntimeMetricsArtifact(
            task_id=task_id,
            status=EvaluationExecutionStatus.SUCCEEDED,
            started_at=now - timedelta(seconds=1),
            completed_at=now,
            duration_seconds=1,
            provider="deepseek",
            model="metrics-smoke",
            token_usage=TokenUsage(
                input_tokens=10,
                output_tokens=5,
                total_tokens=15,
            ),
            model_call_count=1,
            tool_call_counts={"metrics_smoke": 1},
            pricing=PricingSnapshot(),
            estimated_cost=None,
        )
        performance = build_task_performance(
            runtime=runtime,
            queue_wait_seconds=0.01,
            spans=trace_repository.list_spans(task_id),
        )
        performance_repository.upsert(performance)
        restored = performance_repository.get(task_id)
        if restored is None or restored.token_usage.total_tokens != 15:
            raise RuntimeError("性能指标未正确持久化")
        summary = summarize_performance(
            performance_repository.list_since(now - timedelta(minutes=1)),
            window_started_at=now - timedelta(minutes=1),
        )
        if summary.cost_coverage_rate != 0 or summary.total_estimated_cost is not None:
            raise RuntimeError("未知成本被错误地按 0 成本汇总")
        metrics = PrometheusMetrics(CollectorRegistry())
        metrics.record_task(restored)
        prometheus_body = metrics.render()[0].decode("utf-8")
        if task_id in prometheus_body:
            raise RuntimeError("Prometheus 指标不得包含高基数 task_id")
        print(
            json.dumps(
                {
                    "performance_persistence": "OK",
                    "task_id": task_id,
                    "total_tokens": restored.token_usage.total_tokens,
                    "queue_wait_seconds": restored.queue_wait_seconds,
                    "operation_types": sorted(restored.operation_metrics),
                    "cost_coverage_rate": summary.cost_coverage_rate,
                    "prometheus_low_cardinality": True,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        configure_trace_exporter(None)
        config = get_db_config()
        with connect(**config) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM research_tasks WHERE task_id = %s",
                    (task_id,),
                )
            connection.commit()


if __name__ == "__main__":
    main()
