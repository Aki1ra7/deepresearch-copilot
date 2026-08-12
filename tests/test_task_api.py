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
from app.evaluation.results import (
    EvaluationExecutionStatus,
    PricingSnapshot,
    RuntimeMetricsArtifact,
    TokenUsage,
)
from app.observability import InMemoryPerformanceRepository, InMemoryTraceRepository
from app.research.models import (
    GeneratedClaimBatch,
    GeneratedClaimDraft,
    GeneratedClaims,
    GeneratedResearchPlan,
    ResearchPlanDraft,
    ResearchPlanRecord,
    ResearchSubQuestion,
)
from app.quality.models import (
    QualityEvaluation,
    QualityGrade,
    QualityMetrics,
    QualityReportRecord,
)
from app.quality.review_models import (
    JudgeDimensionResult,
    JudgeStatus,
    LLMJudgeVerdict,
    QualityReviewArtifact,
    QualityReviewCycle,
    QualityReviewDecision,
    QualityReviewPolicy,
    RecoveryAttemptRecord,
    RecoveryStatus,
    ReviewDimensionName,
    RuleReviewResult,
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


class InMemoryQualityRepository:
    def initialize(self) -> None:
        return None

    def create_report(self, *, task_id, evaluation):
        return QualityReportRecord(
            report_id="5df80ed2-0ae1-4d12-a14a-a89956f8ec8c",
            task_id=task_id,
            report_version=1,
            created_at=now(),
            **evaluation.model_dump(),
        )


def fake_quality_evaluation() -> QualityEvaluation:
    return QualityEvaluation(
        quality_score=100,
        grade=QualityGrade.A,
        passed=True,
        metrics=QualityMetrics(
            citation_coverage=1,
            numeric_grounding_rate=1,
            source_coverage=1,
            average_evidence_credibility=1,
            origin_transparency=1,
            eligible_claim_count=0,
            cited_claim_count=0,
            numeric_token_count=0,
            supported_numeric_token_count=0,
            requested_source_types=["database"],
            captured_source_types=[],
            missing_source_types=[],
        ),
        issues=[],
        claim_assessments=[],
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


def fake_judge_verdict() -> LLMJudgeVerdict:
    return LLMJudgeVerdict(
        status=JudgeStatus.COMPLETED,
        overall_score=100,
        passed=True,
        needs_supplemental_retrieval=False,
        dimensions=[
            JudgeDimensionResult(
                dimension=dimension,
                score=100,
                passed=True,
                rationale="测试审查通过。",
            )
            for dimension in ReviewDimensionName
        ],
        critical_issues=[],
        summary="测试质量审查通过。",
    )


def wait_for_status(client: TestClient, task_id: str, expected: str) -> dict:
    for _ in range(100):
        payload = client.get(f"/api/tasks/{task_id}").json()
        if payload["status"] == expected:
            return payload
        time.sleep(0.01)
    raise AssertionError(f"任务 {task_id} 未进入 {expected}")


def test_pdf_request_detection_respects_explicit_negation() -> None:
    assert server._query_requests_pdf("请生成 PDF 报告") is True
    assert server._query_requests_pdf("不需要生成 PDF") is False
    assert server._query_requests_pdf("无需 PDF，只要 Markdown") is False


def configure_test_server(monkeypatch, repository, fake_run) -> None:
    monkeypatch.setattr(server, "task_repository", repository)
    monkeypatch.setattr(server, "evidence_repository", InMemoryEvidenceRepository())
    monkeypatch.setattr(server, "research_repository", InMemoryResearchRepository())
    monkeypatch.setattr(server, "quality_repository", InMemoryQualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )
    monkeypatch.setattr(server, "validate_llm_configuration", lambda: None)
    monkeypatch.setattr(server, "run_deep_agent", fake_run)

    async def generate_plan(**kwargs):
        return fake_plan()

    async def generate_test_claims(**kwargs):
        return fake_claims()

    monkeypatch.setattr(server, "generate_research_plan", generate_plan)
    monkeypatch.setattr(server, "generate_claims", generate_test_claims)
    monkeypatch.setattr(
        server,
        "evaluate_research_quality",
        lambda **kwargs: fake_quality_evaluation(),
    )

    def skip_quality_artifact(session_dir, report):
        return None

    monkeypatch.setattr(server, "write_quality_artifact", skip_quality_artifact)
    monkeypatch.setattr(
        server,
        "write_quality_review_artifact",
        lambda session_dir, artifact: None,
    )
    monkeypatch.setattr(
        server,
        "write_runtime_metrics",
        lambda session_dir, artifact: session_dir / "runtime_metrics.json",
    )

    def create_test_citation_report(**kwargs):
        return SimpleNamespace(
            markdown="# 测试报告",
            ranking=SimpleNamespace(items=(), duplicate_count=0),
            validation=SimpleNamespace(
                valid=True,
                errors=(),
                reference_numbers=(),
                citation_coverage=1.0,
            ),
            pdf_path=None,
        )

    monkeypatch.setattr(
        server,
        "create_citation_report",
        create_test_citation_report,
    )

    async def judge_test_report(**kwargs):
        return fake_judge_verdict()

    monkeypatch.setattr(server, "judge_research_report", judge_test_report)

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
        trace_payload = None
        performance_payload = None
        for _ in range(100):
            trace_payload = client.get(f"/api/tasks/{task_id}/trace").json()
            if trace_payload["status"] == "completed":
                break
            time.sleep(0.01)
        performance_response = client.get(f"/api/tasks/{task_id}/performance")
        assert performance_response.status_code == 200
        performance_payload = performance_response.json()

    assert completed["result"] == "持久化成功"
    assert completed["started_at"] is not None
    assert completed["completed_at"] is not None
    assert history["tasks"][0]["task_id"] == task_id
    assert trace_payload is not None
    assert trace_payload["status"] == "completed"
    assert trace_payload["operation_counts"] == {
        "database": 1,
        "planning": 1,
        "quality": 1,
        "task": 1,
    }
    assert performance_payload is not None
    assert performance_payload["status"] == "succeeded"
    assert performance_payload["queue_wait_seconds"] >= 0
    assert performance_payload["operation_metrics"]["quality"]["call_count"] == 1


def test_task_performs_at_most_one_quality_recovery(monkeypatch) -> None:
    repository = InMemoryTaskRepository()
    calls: list[str] = []

    async def recoverable_run(query: str, thread_id: str, task_id: str):
        calls.append(query)
        return AgentRunResult(
            "补检索后结果" if len(calls) == 2 else "初始结果",
            Path("unused"),
        )

    configure_test_server(monkeypatch, repository, recoverable_run)
    failed_judge = LLMJudgeVerdict(
        status=JudgeStatus.COMPLETED,
        overall_score=60,
        passed=False,
        needs_supplemental_retrieval=True,
        recovery_query="补充官方市场数据来源",
        dimensions=[
            JudgeDimensionResult(
                dimension=dimension,
                score=60,
                passed=False,
                rationale="核心来源不完整。",
            )
            for dimension in ReviewDimensionName
        ],
        critical_issues=["核心来源不完整"],
        summary="需要一次聚焦补检索。",
    )
    verdicts = iter([failed_judge, fake_judge_verdict()])

    async def sequential_judge(**kwargs):
        return next(verdicts)

    captured_artifacts: list[QualityReviewArtifact] = []
    monkeypatch.setattr(server, "judge_research_report", sequential_judge)
    monkeypatch.setattr(
        server,
        "write_quality_review_artifact",
        lambda session_dir, artifact: captured_artifacts.append(artifact),
    )

    with TestClient(server.app) as client:
        created = client.post(
            "/api/task",
            json={"query": "测试补检索", "thread_id": "thread-recovery"},
        ).json()
        completed = wait_for_status(client, created["task_id"], "succeeded")

    assert completed["result"] == "补检索后结果"
    assert len(calls) == 2
    assert len(captured_artifacts) == 1
    assert len(captured_artifacts[0].cycles) == 2
    assert captured_artifacts[0].recovery.status == RecoveryStatus.COMPLETED
    assert captured_artifacts[0].final_passed is True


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

    assert failed["error_code"] == "EXTERNAL_SERVICE_UNAVAILABLE"
    assert failed["error_message"] == "任务依赖的外部服务暂时不可用。"
    assert failed["error_retryable"] is True
    assert "重新执行" in failed["error_suggestion"]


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


def test_runtime_metrics_endpoint_returns_validated_artifact(monkeypatch, tmp_path):
    repository = InMemoryTaskRepository()
    record = repository.create_task(
        task_id="11111111-1111-1111-1111-111111111111",
        thread_id="metrics-thread",
        query_text="metrics",
        output_dir="output/session_metrics/task_metrics",
    )
    monkeypatch.setattr(server, "task_repository", repository)
    monkeypatch.setattr(server, "evidence_repository", InMemoryEvidenceRepository())
    monkeypatch.setattr(server, "research_repository", InMemoryResearchRepository())
    monkeypatch.setattr(server, "quality_repository", InMemoryQualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )
    monkeypatch.setattr(server, "project_root", tmp_path)
    monkeypatch.setattr(server, "output_dir", tmp_path / "output")
    metrics_dir = tmp_path / record.output_dir
    metrics_dir.mkdir(parents=True)
    timestamp = datetime.now(timezone.utc)
    artifact = RuntimeMetricsArtifact(
        task_id=record.task_id,
        status=EvaluationExecutionStatus.SUCCEEDED,
        started_at=timestamp,
        completed_at=timestamp,
        duration_seconds=1.5,
        provider="deepseek",
        model="test-model",
        token_usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
        model_call_count=1,
        pricing=PricingSnapshot(),
    )
    (metrics_dir / "runtime_metrics.json").write_text(
        artifact.model_dump_json(), encoding="utf-8"
    )

    with TestClient(server.app) as client:
        response = client.get(f"/api/tasks/{record.task_id}/runtime-metrics")

    assert response.status_code == 200
    assert response.json()["token_usage"]["total_tokens"] == 15
    assert response.json()["estimated_cost"] is None


def test_quality_review_endpoint_returns_validated_artifact(monkeypatch, tmp_path):
    repository = InMemoryTaskRepository()
    record = repository.create_task(
        task_id="22222222-2222-2222-2222-222222222222",
        thread_id="quality-review-thread",
        query_text="quality review",
        output_dir="output/session_quality/task_quality",
    )
    monkeypatch.setattr(server, "task_repository", repository)
    monkeypatch.setattr(server, "evidence_repository", InMemoryEvidenceRepository())
    monkeypatch.setattr(server, "research_repository", InMemoryResearchRepository())
    monkeypatch.setattr(server, "quality_repository", InMemoryQualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )
    monkeypatch.setattr(server, "project_root", tmp_path)
    monkeypatch.setattr(server, "output_dir", tmp_path / "output")
    review_dir = tmp_path / record.output_dir
    review_dir.mkdir(parents=True)
    timestamp = datetime.now(timezone.utc)
    artifact = QualityReviewArtifact(
        task_id=record.task_id,
        policy=QualityReviewPolicy(),
        cycles=[
            QualityReviewCycle(
                cycle_index=0,
                quality_report_id="33333333-3333-3333-3333-333333333333",
                quality_report_version=1,
                evidence_count=3,
                claim_count=2,
                rule_review=RuleReviewResult(
                    score=100,
                    passed=True,
                    recovery_eligible=False,
                    hard_failure=False,
                ),
                judge_verdict=fake_judge_verdict(),
                decision=QualityReviewDecision(
                    passed=True,
                    should_recover=False,
                ),
                created_at=timestamp,
            )
        ],
        recovery=RecoveryAttemptRecord(
            status=RecoveryStatus.NOT_NEEDED,
            attempted=False,
            evidence_count_before=3,
            evidence_count_after=3,
        ),
        final_passed=True,
        created_at=timestamp,
    )
    (review_dir / "quality_review.json").write_text(
        artifact.model_dump_json(), encoding="utf-8"
    )

    with TestClient(server.app) as client:
        response = client.get(f"/api/tasks/{record.task_id}/quality-review")

    assert response.status_code == 200
    assert response.json()["final_passed"] is True
    assert response.json()["cycles"][0]["judge_verdict"]["overall_score"] == 100
