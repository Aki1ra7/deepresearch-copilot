"""结构化研究计划查询 API 测试。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.api import server
from app.observability import InMemoryPerformanceRepository, InMemoryTraceRepository
from app.research.models import (
    ResearchPlanDraft,
    ResearchPlanRecord,
    ResearchSubQuestion,
)


TASK_ID = "86ba03cf-a828-4e1f-bf66-199ef8a9dac3"


class TaskRepository:
    def initialize(self):
        return 0

    def get_task(self, task_id):
        return object() if task_id == TASK_ID else None


class EvidenceRepository:
    def initialize(self):
        return None


class QualityRepository:
    def initialize(self):
        return None


class ResearchRepository:
    def __init__(self, plan):
        self.plan = plan

    def initialize(self):
        return None

    def get_latest_plan(self, task_id):
        return self.plan if task_id == TASK_ID else None


def plan_record() -> ResearchPlanRecord:
    return ResearchPlanRecord(
        plan_id="b3ecc877-b090-49af-ad6b-cb10ce83d5ab",
        task_id=TASK_ID,
        plan_version=1,
        plan=ResearchPlanDraft(
            objective="验证订单数量与统计区间",
            subquestions=[
                ResearchSubQuestion(
                    question_id="Q1",
                    question="订单总数和日期范围是什么？",
                    rationale="建立统计口径",
                    source_types=["database"],
                    search_queries=["统计订单总数、最早日期和最晚日期"],
                    expected_evidence="订单总数、最早日期和最晚日期",
                )
            ],
            report_outline=["统计口径", "查询结果"],
            constraints=["仿真数据声明"],
        ),
        generation_attempts=1,
        created_at=datetime.now(timezone.utc),
    )


def test_plan_can_be_queried_by_task(monkeypatch) -> None:
    monkeypatch.setattr(server, "task_repository", TaskRepository())
    monkeypatch.setattr(server, "evidence_repository", EvidenceRepository())
    monkeypatch.setattr(server, "research_repository", ResearchRepository(plan_record()))
    monkeypatch.setattr(server, "quality_repository", QualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )

    with TestClient(server.app) as client:
        response = client.get(f"/api/tasks/{TASK_ID}/plan")

    assert response.status_code == 200
    payload = response.json()
    assert payload["plan_version"] == 1
    assert payload["generation_attempts"] == 1
    assert payload["plan"]["subquestions"][0]["source_types"] == ["database"]


def test_plan_api_returns_404_for_unknown_task(monkeypatch) -> None:
    monkeypatch.setattr(server, "task_repository", TaskRepository())
    monkeypatch.setattr(server, "evidence_repository", EvidenceRepository())
    monkeypatch.setattr(server, "research_repository", ResearchRepository(None))
    monkeypatch.setattr(server, "quality_repository", QualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )

    with TestClient(server.app) as client:
        response = client.get(
            "/api/tasks/00000000-0000-0000-0000-000000000000/plan"
        )

    assert response.status_code == 404
