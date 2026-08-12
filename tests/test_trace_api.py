from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.api import server
from app.observability import (
    InMemoryPerformanceRepository,
    InMemoryTraceRepository,
    TraceSpanRecord,
)
from app.tasking.models import ResearchTask, TaskStatus


TASK_ID = "00000000-0000-0000-0000-000000000042"


class TaskRepository:
    def initialize(self) -> int:
        return 0

    def get_task(self, task_id: str):
        if task_id != TASK_ID:
            return None
        timestamp = datetime.now(timezone.utc)
        return ResearchTask(
            task_id=TASK_ID,
            thread_id="trace-api-thread",
            query_text="trace api",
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


def _span(
    *,
    span_id: str,
    parent_span_id: str | None,
    name: str,
    operation_type: str,
) -> TraceSpanRecord:
    started_at = datetime.now(timezone.utc)
    return TraceSpanRecord(
        trace_id="1" * 32,
        span_id=span_id,
        parent_span_id=parent_span_id,
        task_id=TASK_ID,
        thread_id="trace-api-thread",
        name=name,
        kind="internal",
        status_code="ok",
        started_at=started_at,
        ended_at=started_at + timedelta(milliseconds=10),
        duration_ms=10,
        attributes={"operation.type": operation_type},
    )


def _configure(monkeypatch) -> InMemoryTraceRepository:
    trace_repository = InMemoryTraceRepository()
    trace_repository.save_spans(
        [
            _span(
                span_id="1" * 16,
                parent_span_id=None,
                name="research.task",
                operation_type="task",
            ),
            _span(
                span_id="2" * 16,
                parent_span_id="1" * 16,
                name="agent.deep_research",
                operation_type="agent",
            ),
        ]
    )
    monkeypatch.setattr(server, "task_repository", TaskRepository())
    monkeypatch.setattr(server, "evidence_repository", EmptyRepository())
    monkeypatch.setattr(server, "research_repository", EmptyRepository())
    monkeypatch.setattr(server, "quality_repository", EmptyRepository())
    monkeypatch.setattr(server, "trace_repository", trace_repository)
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )
    return trace_repository


def test_task_trace_api_returns_nested_call_tree(monkeypatch) -> None:
    _configure(monkeypatch)

    with TestClient(server.app) as client:
        response = client.get(f"/api/tasks/{TASK_ID}/trace")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "completed"
    assert payload["span_count"] == 2
    assert payload["operation_counts"] == {"agent": 1, "task": 1}
    assert payload["roots"][0]["children"][0]["span"]["name"] == (
        "agent.deep_research"
    )


def test_task_trace_api_returns_404_for_unknown_task(monkeypatch) -> None:
    _configure(monkeypatch)

    with TestClient(server.app) as client:
        response = client.get(
            "/api/tasks/00000000-0000-0000-0000-000000000099/trace"
        )

    assert response.status_code == 404
