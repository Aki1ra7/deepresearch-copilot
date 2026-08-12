from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.api import server
from app.evaluation.results import (
    EvaluationExecutionStatus,
    PricingSnapshot,
    RuntimeMetricsArtifact,
    TokenUsage,
)
from app.observability import (
    InMemoryPerformanceRepository,
    InMemoryTraceRepository,
    build_task_performance,
)
from app.tasking.models import ResearchTask, TaskStatus


TASK_ID = "00000000-0000-0000-0000-000000000053"


class TaskRepository:
    def initialize(self) -> int:
        return 0

    def get_task(self, task_id: str):
        if task_id != TASK_ID:
            return None
        timestamp = datetime.now(timezone.utc)
        return ResearchTask(
            task_id=TASK_ID,
            thread_id="performance-api-thread",
            query_text="performance api",
            status=TaskStatus.SUCCEEDED,
            output_dir=None,
            result_text=None,
            error_code=None,
            error_message=None,
            cancellation_requested_at=None,
            queued_at=timestamp,
            started_at=timestamp,
            completed_at=timestamp,
            created_at=timestamp,
            updated_at=timestamp,
        )


class EmptyRepository:
    def initialize(self):
        return None


def _configure(monkeypatch) -> None:
    now = datetime.now(timezone.utc)
    runtime = RuntimeMetricsArtifact(
        task_id=TASK_ID,
        status=EvaluationExecutionStatus.SUCCEEDED,
        started_at=now - timedelta(seconds=4),
        completed_at=now,
        duration_seconds=4,
        provider="deepseek",
        model="test-model",
        token_usage=TokenUsage(
            input_tokens=20,
            output_tokens=10,
            total_tokens=30,
        ),
        model_call_count=1,
        tool_call_counts={"internet_search": 1},
        pricing=PricingSnapshot(),
    )
    performance_repository = InMemoryPerformanceRepository()
    performance_repository.upsert(
        build_task_performance(
            runtime=runtime,
            queue_wait_seconds=0.1,
            spans=[],
        )
    )
    monkeypatch.setattr(server, "task_repository", TaskRepository())
    monkeypatch.setattr(server, "evidence_repository", EmptyRepository())
    monkeypatch.setattr(server, "research_repository", EmptyRepository())
    monkeypatch.setattr(server, "quality_repository", EmptyRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(server, "performance_repository", performance_repository)


def test_task_performance_and_window_summary_can_be_queried(monkeypatch) -> None:
    _configure(monkeypatch)

    with TestClient(server.app) as client:
        task_response = client.get(f"/api/tasks/{TASK_ID}/performance")
        summary_response = client.get("/api/metrics/summary", params={"hours": 24})

    assert task_response.status_code == 200
    assert task_response.json()["token_usage"]["total_tokens"] == 30
    assert task_response.json()["estimated_cost"] is None
    assert summary_response.status_code == 200
    summary = summary_response.json()
    assert summary["task_count"] == 1
    assert summary["p95_duration_seconds"] == 4
    assert summary["cost_coverage_rate"] == 0


def test_prometheus_endpoint_uses_text_exposition_format(monkeypatch) -> None:
    _configure(monkeypatch)

    with TestClient(server.app) as client:
        response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "deepresearch_task_duration_seconds" in response.text
