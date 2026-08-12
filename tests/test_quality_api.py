"""M2-5 quality report read API tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.api import server
from app.observability import InMemoryPerformanceRepository, InMemoryTraceRepository
from app.quality.models import (
    QualityEvaluation,
    QualityGrade,
    QualityMetrics,
    QualityReportRecord,
)


class TaskRepository:
    def __init__(self, task_id: str) -> None:
        self.task_id = task_id

    def initialize(self) -> int:
        return 0

    def get_task(self, task_id: str):
        return object() if task_id == self.task_id else None


class EmptyRepository:
    def initialize(self) -> None:
        return None


class QualityRepository(EmptyRepository):
    def __init__(self, report: QualityReportRecord | None) -> None:
        self.report = report

    def get_latest_report(self, task_id: str):
        return self.report


def quality_report(task_id: str) -> QualityReportRecord:
    evaluation = QualityEvaluation(
        quality_score=92.5,
        grade=QualityGrade.A,
        passed=True,
        metrics=QualityMetrics(
            citation_coverage=1,
            numeric_grounding_rate=0.9,
            source_coverage=1,
            average_evidence_credibility=0.9,
            origin_transparency=1,
            eligible_claim_count=5,
            cited_claim_count=5,
            numeric_token_count=10,
            supported_numeric_token_count=9,
            requested_source_types=["database"],
            captured_source_types=["database"],
            missing_source_types=[],
        ),
        issues=[],
        claim_assessments=[],
    )
    return QualityReportRecord(
        report_id=str(uuid.uuid4()),
        task_id=task_id,
        report_version=1,
        created_at=datetime.now(timezone.utc),
        **evaluation.model_dump(),
    )


def configure(monkeypatch, task_id: str, report: QualityReportRecord | None) -> None:
    monkeypatch.setattr(server, "task_repository", TaskRepository(task_id))
    monkeypatch.setattr(server, "evidence_repository", EmptyRepository())
    monkeypatch.setattr(server, "research_repository", EmptyRepository())
    monkeypatch.setattr(server, "quality_repository", QualityRepository(report))
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )


def test_quality_report_can_be_queried(monkeypatch) -> None:
    task_id = str(uuid.uuid4())
    configure(monkeypatch, task_id, quality_report(task_id))

    with TestClient(server.app) as client:
        response = client.get(f"/api/tasks/{task_id}/quality")

    assert response.status_code == 200
    payload = response.json()
    assert payload["quality_score"] == 92.5
    assert payload["grade"] == "A"
    assert payload["metrics"]["numeric_grounding_rate"] == 0.9


def test_quality_api_returns_404_before_report_exists(monkeypatch) -> None:
    task_id = str(uuid.uuid4())
    configure(monkeypatch, task_id, None)

    with TestClient(server.app) as client:
        response = client.get(f"/api/tasks/{task_id}/quality")

    assert response.status_code == 404
    assert "尚未生成质量报告" in response.json()["detail"]
