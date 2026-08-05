"""使用内存仓储验证任务 API 的成功、失败、取消与历史查询。"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.agent.main_agent import AgentRunResult
from app.api import server
from app.evidence.models import ClaimStatus, ClaimType
from app.research.models import (
    GeneratedClaimBatch,
    GeneratedClaimDraft,
    GeneratedClaims,
    GeneratedResearchPlan,
    ResearchPlanDraft,
    ResearchPlanRecord,
    ResearchSubQuestion,
)
from app.tasking.models import (
    ResearchTask,
    TaskNotFoundError,
    TaskStatus,
    ensure_transition_allowed,
)


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class InMemoryTaskRepository:
    def __init__(self) -> None:
        self.tasks: dict[str, ResearchTask] = {}
        self.lock = Lock()

    def initialize(self) -> int:
        return 0

    def create_task(
        self,
        *,
        task_id: str,
        thread_id: str,
        query_text: str,
        output_dir: str,
    ) -> ResearchTask:
        timestamp = now()
        task = ResearchTask(
            task_id=task_id,
            thread_id=thread_id,
            query_text=query_text,
            status=TaskStatus.QUEUED,
            output_dir=output_dir,
            result_text=None,
            error_code=None,
            error_message=None,
            cancellation_requested_at=None,
            queued_at=timestamp,
            started_at=None,
            completed_at=None,
            created_at=timestamp,
            updated_at=timestamp,
        )
        with self.lock:
            self.tasks[task_id] = task
        return task

    def get_task(self, task_id: str) -> ResearchTask | None:
        with self.lock:
            return self.tasks.get(task_id)

    def list_tasks(self, *, thread_id=None, status=None, limit=50):
        with self.lock:
            values = list(self.tasks.values())
        if thread_id:
            values = [task for task in values if task.thread_id == thread_id]
        if status:
            values = [task for task in values if task.status == status]
        return sorted(values, key=lambda task: task.created_at, reverse=True)[:limit]

    def transition(
        self,
        task_id: str,
        target: TaskStatus,
        *,
        result_text=None,
        error_code=None,
        error_message=None,
    ) -> ResearchTask:
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(task_id)
            ensure_transition_allowed(task.status, target)
            timestamp = now()
            task = replace(
                task,
                status=target,
                started_at=(
                    task.started_at or timestamp
                    if target == TaskStatus.RUNNING
                    else task.started_at
                ),
                completed_at=(
                    timestamp
                    if target
                    in {
                        TaskStatus.SUCCEEDED,
                        TaskStatus.FAILED,
                        TaskStatus.CANCELLED,
                    }
                    else task.completed_at
                ),
                result_text=result_text,
                error_code=error_code,
                error_message=error_message,
                updated_at=timestamp,
            )
            self.tasks[task_id] = task
            return task

    def request_cancellation(self, task_id: str) -> ResearchTask:
        with self.lock:
            task = self.tasks[task_id]
            task = replace(task, cancellation_requested_at=now(), updated_at=now())
            self.tasks[task_id] = task
            return task

    def cancel_if_active(self, task_id: str) -> ResearchTask:
        task = self.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(task_id)
        if task.status in {TaskStatus.QUEUED, TaskStatus.RUNNING}:
            return self.transition(task_id, TaskStatus.CANCELLED)
        return task

    def replace_artifacts(self, task_id, artifacts) -> None:
        return None

    def list_artifacts(self, task_id):
        return []


class InMemoryEvidenceRepository:
    def initialize(self) -> None:
        return None

    def list_evidence(self, task_id, *, source_type=None, limit=100):
        return []

    def list_claims(self, task_id, *, claim_type=None, limit=100):
        return []

    def replace_claims(self, task_id, writes):
        self.writes = writes
        return [item.claim for item in writes]


class InMemoryResearchRepository:
    def initialize(self) -> None:
        return None

    def create_plan(self, *, task_id, plan, generation_attempts):
        return ResearchPlanRecord(
            plan_id="f585ff34-c73f-4614-b54b-d54a4138cc30",
            task_id=task_id,
            plan_version=1,
            plan=plan,
            generation_attempts=generation_attempts,
            created_at=now(),
        )


def fake_plan() -> GeneratedResearchPlan:
    return GeneratedResearchPlan(
        plan=ResearchPlanDraft(
            objective="验证测试任务的执行结果",
            subquestions=[
                ResearchSubQuestion(
                    question_id="Q1",
                    question="测试任务能否正确完成？",
                    rationale="验证任务状态机",
                    source_types=["database"],
                    search_queries=["测试任务"],
                    expected_evidence="任务执行结果",
                )
            ],
            report_outline=["测试结果"],
            constraints=["事实与推断分离"],
        ),
        attempts=1,
    )


def fake_claims() -> GeneratedClaims:
    return GeneratedClaims(
        batch=GeneratedClaimBatch(
            claims=[
                GeneratedClaimDraft(
                    claim_type=ClaimType.INFERENCE,
                    text="测试仓储未提供真实 Evidence。",
                    status=ClaimStatus.INSUFFICIENT_EVIDENCE,
                    confidence_score=0,
                    citations=[],
                )
            ]
        ),
        attempts=0,
    )


def wait_for_status(client: TestClient, task_id: str, expected: str) -> dict:
    for _ in range(100):
        payload = client.get(f"/api/tasks/{task_id}").json()
        if payload["status"] == expected:
            return payload
        time.sleep(0.01)
    raise AssertionError(f"任务 {task_id} 未进入 {expected}")


def configure_test_server(monkeypatch, repository, fake_run) -> None:
    monkeypatch.setattr(server, "task_repository", repository)
    monkeypatch.setattr(server, "evidence_repository", InMemoryEvidenceRepository())
    monkeypatch.setattr(server, "research_repository", InMemoryResearchRepository())
    monkeypatch.setattr(server, "validate_llm_configuration", lambda: None)
    monkeypatch.setattr(server, "run_deep_agent", fake_run)

    async def generate_plan(**kwargs):
        return fake_plan()

    async def generate_test_claims(**kwargs):
        return fake_claims()

    monkeypatch.setattr(server, "generate_research_plan", generate_plan)
    monkeypatch.setattr(server, "generate_claims", generate_test_claims)

    def create_test_citation_report(**kwargs):
        return SimpleNamespace(
            ranking=SimpleNamespace(items=(), duplicate_count=0),
            validation=SimpleNamespace(reference_numbers=(), citation_coverage=1.0),
            pdf_path=None,
        )

    monkeypatch.setattr(
        server,
        "create_citation_report",
        create_test_citation_report,
    )

    async def skip_artifacts(task_id: str, session_dir: Path) -> None:
        return None

    monkeypatch.setattr(server, "_persist_artifacts", skip_artifacts)
    server.active_tasks.clear()
    server.active_task_by_thread.clear()


def test_task_success_is_persisted_and_listed(monkeypatch) -> None:
    repository = InMemoryTaskRepository()

    async def successful_run(query: str, thread_id: str, task_id: str):
        return AgentRunResult("持久化成功", Path("unused"))

    configure_test_server(monkeypatch, repository, successful_run)
    with TestClient(server.app) as client:
        created = client.post(
            "/api/task",
            json={"query": "测试成功任务", "thread_id": "thread-success"},
        )
        assert created.status_code == 200
        task_id = created.json()["task_id"]
        completed = wait_for_status(client, task_id, "succeeded")
        history = client.get(
            "/api/tasks", params={"thread_id": "thread-success", "limit": 1}
        ).json()

    assert completed["result"] == "持久化成功"
    assert completed["started_at"] is not None
    assert completed["completed_at"] is not None
    assert history["tasks"][0]["task_id"] == task_id


def test_task_failure_reason_is_persisted(monkeypatch) -> None:
    repository = InMemoryTaskRepository()

    async def failed_run(query: str, thread_id: str, task_id: str):
        raise RuntimeError("模型服务暂时不可用")

    configure_test_server(monkeypatch, repository, failed_run)
    with TestClient(server.app) as client:
        created = client.post(
            "/api/task",
            json={"query": "测试失败任务", "thread_id": "thread-failed"},
        ).json()
        failed = wait_for_status(client, created["task_id"], "failed")

    assert failed["error_code"] == "RuntimeError"
    assert failed["error_message"] == "模型服务暂时不可用"


def test_running_task_can_be_cancelled_by_task_id(monkeypatch) -> None:
    repository = InMemoryTaskRepository()

    async def long_run(query: str, thread_id: str, task_id: str):
        await asyncio.sleep(60)
        return AgentRunResult("不应完成", Path("unused"))

    configure_test_server(monkeypatch, repository, long_run)
    with TestClient(server.app) as client:
        created = client.post(
            "/api/task",
            json={"query": "测试取消任务", "thread_id": "thread-cancel"},
        ).json()
        task_id = created["task_id"]
        response = client.post(f"/api/tasks/{task_id}/cancel")
        assert response.status_code == 200
        cancelled = wait_for_status(client, task_id, "cancelled")

    assert cancelled["cancellation_requested_at"] is not None
    assert cancelled["completed_at"] is not None
