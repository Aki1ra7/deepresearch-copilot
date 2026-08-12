"""FastAPI 接口层：持久化任务状态机、后台 Agent、文件与 WebSocket。"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List

import uvicorn
from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.exceptions import RequestValidationError
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel, Field

from app.agent.llm import LLMConfigurationError, get_llm_settings, validate_llm_configuration
from app.agent.main_agent import AgentRunResult, run_deep_agent
from app.api.monitor import manager, monitor
from app.api.errors import (
    classify_exception,
    classify_stored_error,
    get_public_error,
    public_http_error,
    redact_sensitive_text,
)
from app.config import is_configured_value
from app.evidence import (
    ClaimRecord,
    ClaimType,
    EvidenceRecord,
    EvidenceSourceType,
    MySQLEvidenceRepository,
)
from app.evidence.repository import EvidenceRepositoryError
from app.evaluation.results import EvaluationExecutionStatus, RuntimeMetricsArtifact
from app.evaluation.telemetry import (
    reset_runtime_tracking,
    start_runtime_tracking,
    write_runtime_metrics,
)
from app.observability import (
    MySQLPerformanceRepository,
    MySQLTraceRepository,
    PerformanceRepositoryError,
    TraceRepositoryError,
    build_task_performance,
    build_task_trace_report,
    configure_trace_exporter,
    prometheus_metrics,
    summarize_performance,
    task_trace,
    traced_operation,
    write_task_performance,
)
from app.research import (
    MySQLResearchRepository,
    ResearchPlanRecord,
    build_claim_writes,
    format_plan_for_agent,
    generate_claims,
    generate_research_plan,
)
from app.research.repository import ResearchRepositoryError
from app.reporting import CitationReportResult, create_citation_report
from app.quality import (
    QualityReviewArtifact,
    QualityReviewCycle,
    QualityReviewPolicy,
    RecoveryAttemptRecord,
    RecoveryStatus,
    MySQLQualityRepository,
    build_supplemental_retrieval_prompt,
    build_claim_quality_updates,
    decide_quality_review,
    evaluate_research_quality,
    evaluate_rule_review,
    get_quality_review_policy,
    judge_error_verdict,
    judge_research_report,
    recovery_tool_budget,
    write_quality_artifact,
    write_quality_review_artifact,
)
from app.quality.repository import QualityRepositoryError
from app.tasking import MySQLTaskRepository, NewArtifact, ResearchTask, TaskStatus
from app.tasking.models import (
    ArtifactRecord,
    TaskRepositoryError,
    TERMINAL_STATUSES,
)
from app.tasking.repository import utc_datetime_from_timestamp


current_dir = Path(__file__).resolve().parent
project_root = current_dir.parent
output_dir = project_root / "output"
updated_dir = project_root / "updated"
output_dir.mkdir(exist_ok=True)
updated_dir.mkdir(exist_ok=True)

THREAD_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PDF_NEGATION_PATTERN = re.compile(
    r"(?i)(?:不需要|无需|无须|不要|不用|不)(?:再)?(?:生成|输出|导出)?\s*PDF"
)
task_repository = MySQLTaskRepository()
evidence_repository = MySQLEvidenceRepository()
research_repository = MySQLResearchRepository()
quality_repository = MySQLQualityRepository()
trace_repository = MySQLTraceRepository()
performance_repository = MySQLPerformanceRepository()


@dataclass(frozen=True)
class ActiveTask:
    task_id: str
    thread_id: str
    asyncio_task: asyncio.Task[None]


@dataclass(frozen=True)
class QualityCycleArtifacts:
    evidence: list[EvidenceRecord]
    claims: list[ClaimRecord]
    citation_report: CitationReportResult
    review_cycle: QualityReviewCycle


active_tasks: dict[str, ActiveTask] = {}
active_task_by_thread: dict[str, str] = {}


async def _initialize_task_store(app_instance: FastAPI) -> None:
    try:
        recovered = await asyncio.to_thread(task_repository.initialize)
        app_instance.state.task_store_ready = True
        app_instance.state.task_store_error = None
        if recovered:
            print(f"[TaskStore] 已恢复 {recovered} 个进程中断任务为 failed")
    except Exception as error:
        app_instance.state.task_store_ready = False
        app_instance.state.task_store_error = str(error)
        print(f"[TaskStore] 初始化失败: {error}")


async def _initialize_evidence_store(app_instance: FastAPI) -> None:
    try:
        await asyncio.to_thread(evidence_repository.initialize)
        app_instance.state.evidence_store_ready = True
        app_instance.state.evidence_store_error = None
    except Exception as error:
        app_instance.state.evidence_store_ready = False
        app_instance.state.evidence_store_error = str(error)
        print(f"[EvidenceStore] 初始化失败: {error}")


async def _initialize_research_store(app_instance: FastAPI) -> None:
    try:
        await asyncio.to_thread(research_repository.initialize)
        app_instance.state.research_store_ready = True
        app_instance.state.research_store_error = None
    except Exception as error:
        app_instance.state.research_store_ready = False
        app_instance.state.research_store_error = str(error)
        print(f"[ResearchStore] 初始化失败: {error}")


async def _initialize_quality_store(app_instance: FastAPI) -> None:
    try:
        await asyncio.to_thread(quality_repository.initialize)
        app_instance.state.quality_store_ready = True
        app_instance.state.quality_store_error = None
    except Exception as error:
        app_instance.state.quality_store_ready = False
        app_instance.state.quality_store_error = str(error)
        print(f"[QualityStore] 初始化失败: {error}")


async def _initialize_trace_store(app_instance: FastAPI) -> None:
    try:
        await asyncio.to_thread(trace_repository.initialize)
        configure_trace_exporter(trace_repository)
        app_instance.state.trace_store_ready = True
        app_instance.state.trace_store_error = None
    except Exception as error:
        configure_trace_exporter(None)
        app_instance.state.trace_store_ready = False
        app_instance.state.trace_store_error = str(error)
        print(f"[TraceStore] 初始化失败: {error}")


async def _initialize_performance_store(app_instance: FastAPI) -> None:
    try:
        await asyncio.to_thread(performance_repository.initialize)
        app_instance.state.performance_store_ready = True
        app_instance.state.performance_store_error = None
    except Exception as error:
        app_instance.state.performance_store_ready = False
        app_instance.state.performance_store_error = str(error)
        print(f"[PerformanceStore] 初始化失败: {error}")


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """绑定事件循环，初始化任务与证据表，并清理本进程后台任务。"""

    loop = asyncio.get_running_loop()
    manager.set_loop(loop)
    app_instance.state.task_store_ready = False
    app_instance.state.task_store_error = None
    app_instance.state.task_store_lock = asyncio.Lock()
    app_instance.state.evidence_store_ready = False
    app_instance.state.evidence_store_error = None
    app_instance.state.evidence_store_lock = asyncio.Lock()
    app_instance.state.research_store_ready = False
    app_instance.state.research_store_error = None
    app_instance.state.research_store_lock = asyncio.Lock()
    app_instance.state.quality_store_ready = False
    app_instance.state.quality_store_error = None
    app_instance.state.quality_store_lock = asyncio.Lock()
    app_instance.state.trace_store_ready = False
    app_instance.state.trace_store_error = None
    app_instance.state.trace_store_lock = asyncio.Lock()
    app_instance.state.performance_store_ready = False
    app_instance.state.performance_store_error = None
    app_instance.state.performance_store_lock = asyncio.Lock()
    await _initialize_task_store(app_instance)
    await _initialize_evidence_store(app_instance)
    await _initialize_research_store(app_instance)
    await _initialize_quality_store(app_instance)
    await _initialize_trace_store(app_instance)
    await _initialize_performance_store(app_instance)
    print(f"[Server] WebSocket Manager bound to loop: {id(loop)}")
    try:
        yield
    finally:
        running = [
            handle.asyncio_task
            for handle in active_tasks.values()
            if not handle.asyncio_task.done()
        ]
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)


app = FastAPI(title="DeepAgents API", lifespan=lifespan)


@app.exception_handler(HTTPException)
async def safe_http_exception_handler(
    request: Request,
    error: HTTPException,
) -> JSONResponse:
    """统一返回可行动错误，同时避免 5xx 把内部连接信息传给前端。"""

    del request
    public_error = public_http_error(error.status_code, error.detail)
    detail = (
        redact_sensitive_text(error.detail)
        if error.status_code < 500
        else public_error.message
    )
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": detail, "error": public_error.model_dump()},
        headers=error.headers,
    )


@app.exception_handler(RequestValidationError)
async def safe_validation_exception_handler(
    request: Request,
    error: RequestValidationError,
) -> JSONResponse:
    del request, error
    public_error = get_public_error("INVALID_REQUEST")
    return JSONResponse(
        status_code=422,
        content={"detail": public_error.message, "error": public_error.model_dump()},
    )


@app.exception_handler(Exception)
async def safe_unhandled_exception_handler(
    request: Request,
    error: Exception,
) -> JSONResponse:
    public_error = get_public_error("SERVICE_UNAVAILABLE")
    print(
        "[HTTP] 未处理异常 "
        f"method={request.method} path={request.url.path} "
        f"internal={type(error).__name__}: {redact_sensitive_text(error, limit=500)}"
    )
    return JSONResponse(
        status_code=500,
        content={"detail": public_error.message, "error": public_error.model_dump()},
    )
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TaskRequest(BaseModel):
    """创建一次独立任务；thread_id 只表示会话归属。"""

    query: str = Field(min_length=1, max_length=20_000)
    thread_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )


def _validate_thread_id(thread_id: str) -> str:
    if not THREAD_ID_PATTERN.fullmatch(thread_id):
        raise HTTPException(status_code=422, detail="thread_id 格式非法")
    return thread_id


async def _require_task_store() -> None:
    if getattr(app.state, "task_store_ready", False):
        return
    async with app.state.task_store_lock:
        if not getattr(app.state, "task_store_ready", False):
            await _initialize_task_store(app)
    if not getattr(app.state, "task_store_ready", False):
        raise HTTPException(
            status_code=503,
            detail="任务持久化服务不可用，请确认 MySQL 已启动并完成配置。",
        )


async def _require_evidence_store() -> None:
    if getattr(app.state, "evidence_store_ready", False):
        return
    async with app.state.evidence_store_lock:
        if not getattr(app.state, "evidence_store_ready", False):
            await _initialize_evidence_store(app)
    if not getattr(app.state, "evidence_store_ready", False):
        raise HTTPException(
            status_code=503,
            detail="证据持久化服务不可用，请确认 MySQL 已启动并完成配置。",
        )


async def _require_research_store() -> None:
    if getattr(app.state, "research_store_ready", False):
        return
    async with app.state.research_store_lock:
        if not getattr(app.state, "research_store_ready", False):
            await _initialize_research_store(app)
    if not getattr(app.state, "research_store_ready", False):
        raise HTTPException(
            status_code=503,
            detail="研究计划持久化服务不可用，请确认 MySQL 已启动并完成配置。",
        )


async def _require_quality_store() -> None:
    if getattr(app.state, "quality_store_ready", False):
        return
    async with app.state.quality_store_lock:
        if not getattr(app.state, "quality_store_ready", False):
            await _initialize_quality_store(app)
    if not getattr(app.state, "quality_store_ready", False):
        raise HTTPException(
            status_code=503,
            detail="质量报告持久化服务不可用，请确认 MySQL 已启动并完成配置。",
        )


async def _require_trace_store() -> None:
    if getattr(app.state, "trace_store_ready", False):
        return
    async with app.state.trace_store_lock:
        if not getattr(app.state, "trace_store_ready", False):
            await _initialize_trace_store(app)
    if not getattr(app.state, "trace_store_ready", False):
        raise HTTPException(
            status_code=503,
            detail="Trace 持久化服务不可用，请确认 MySQL 已启动并完成配置。",
        )


async def _require_performance_store() -> None:
    if getattr(app.state, "performance_store_ready", False):
        return
    async with app.state.performance_store_lock:
        if not getattr(app.state, "performance_store_ready", False):
            await _initialize_performance_store(app)
    if not getattr(app.state, "performance_store_ready", False):
        raise HTTPException(
            status_code=503,
            detail="性能指标持久化服务不可用，请确认 MySQL 已启动并完成配置。",
        )


def _isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _serialize_artifact(artifact: ArtifactRecord) -> dict[str, object]:
    return {
        "artifact_id": artifact.artifact_id,
        "task_id": artifact.task_id,
        "name": artifact.name,
        "relative_path": artifact.relative_path,
        "path": artifact.relative_path,
        "media_type": artifact.media_type,
        "size_bytes": artifact.size_bytes,
        "modified_at": _isoformat(artifact.modified_at),
        "created_at": _isoformat(artifact.created_at),
    }


def _serialize_evidence(evidence: EvidenceRecord) -> dict[str, object]:
    return evidence.model_dump(mode="json")


def _serialize_claim(claim: ClaimRecord) -> dict[str, object]:
    return claim.model_dump(mode="json")


def _serialize_plan(plan: ResearchPlanRecord) -> dict[str, object]:
    return plan.model_dump(mode="json")


def _serialize_task(
    task: ResearchTask,
    artifacts: list[ArtifactRecord] | None = None,
) -> dict[str, object]:
    public_error = (
        classify_stored_error(task.error_code, task.error_message)
        if task.status == TaskStatus.FAILED
        else None
    )
    payload: dict[str, object] = {
        "task_id": task.task_id,
        "thread_id": task.thread_id,
        "query": task.query_text,
        "status": task.status.value,
        "output_dir": task.output_dir,
        "output_dir_relative": task.output_dir,
        "result": task.result_text,
        "error_code": public_error.code if public_error else None,
        "error_message": public_error.message if public_error else None,
        "error_suggestion": public_error.suggestion if public_error else None,
        "error_retryable": public_error.retryable if public_error else None,
        "error_category": public_error.category if public_error else None,
        "cancellation_requested_at": _isoformat(task.cancellation_requested_at),
        "queued_at": _isoformat(task.queued_at),
        "started_at": _isoformat(task.started_at),
        "completed_at": _isoformat(task.completed_at),
        "created_at": _isoformat(task.created_at),
        "updated_at": _isoformat(task.updated_at),
    }
    if artifacts is not None:
        payload["artifacts"] = [_serialize_artifact(item) for item in artifacts]
    return payload


def _task_output_relative(thread_id: str, task_id: str) -> str:
    return f"output/session_{thread_id}/task_{task_id}"


def _query_requests_pdf(query: str) -> bool:
    if PDF_NEGATION_PATTERN.search(query):
        return False
    return bool(re.search(r"(?i)(?:\bpdf\b|生成\s*PDF|输出\s*PDF)", query))


def _available_research_sources(
    thread_id: str,
) -> frozenset[EvidenceSourceType]:
    sources = {EvidenceSourceType.DATABASE}
    if is_configured_value(os.getenv("TAVILY_API_KEY")):
        sources.add(EvidenceSourceType.WEB)
    if all(
        is_configured_value(value)
        for value in (
            os.getenv("RAGFLOW_API_URL"),
            os.getenv("RAGFLOW_API_KEY"),
        )
    ):
        sources.add(EvidenceSourceType.KNOWLEDGE_BASE)
    upload_path = updated_dir / f"session_{thread_id}"
    if upload_path.exists() and any(item.is_file() for item in upload_path.iterdir()):
        sources.add(EvidenceSourceType.UPLOADED_FILE)
    return frozenset(sources)


def _collect_artifacts(session_dir: Path) -> list[NewArtifact]:
    if not session_dir.exists():
        return []

    artifacts: list[NewArtifact] = []
    for file_path in session_dir.rglob("*"):
        if not file_path.is_file():
            continue
        stat = file_path.stat()
        relative_path = file_path.resolve().relative_to(project_root).as_posix()
        if len(relative_path) > 700:
            print(f"[TaskStore] 跳过路径过长的产物: {relative_path}")
            continue
        artifacts.append(
            NewArtifact(
                relative_path=relative_path,
                name=file_path.name,
                media_type=mimetypes.guess_type(file_path.name)[0],
                size_bytes=stat.st_size,
                modified_at=utc_datetime_from_timestamp(stat.st_mtime),
            )
        )
    return artifacts


async def _persist_artifacts(task_id: str, session_dir: Path) -> None:
    artifacts = await asyncio.to_thread(_collect_artifacts, session_dir)
    await asyncio.to_thread(task_repository.replace_artifacts, task_id, artifacts)


async def _run_quality_cycle_inner(
    *,
    query: str,
    task_id: str,
    plan_record: ResearchPlanRecord,
    session_dir: Path,
    final_result: str | None,
    cycle_index: int,
    policy: QualityReviewPolicy,
    recovery_available: bool,
) -> QualityCycleArtifacts:
    evidence = await asyncio.to_thread(
        evidence_repository.list_evidence,
        task_id,
        limit=200,
    )
    generated_claims = await generate_claims(
        query=query,
        final_result=final_result,
        evidence=evidence,
    )
    claims = await asyncio.to_thread(
        evidence_repository.replace_claims,
        task_id,
        build_claim_writes(task_id, generated_claims),
    )
    monitor.report_claims_created(
        claim_count=len(claims),
        generation_attempts=generated_claims.attempts,
    )
    quality_evaluation = await asyncio.to_thread(
        evaluate_research_quality,
        plan=plan_record.plan,
        evidence=evidence,
        claims=claims,
    )
    quality_report = await asyncio.to_thread(
        quality_repository.create_report,
        task_id=task_id,
        evaluation=quality_evaluation,
    )
    quality_updates = build_claim_quality_updates(quality_evaluation)
    if quality_updates:
        claims = await asyncio.to_thread(
            evidence_repository.apply_claim_quality_updates,
            task_id,
            quality_updates,
        )
    await asyncio.to_thread(
        write_quality_artifact,
        session_dir,
        quality_report,
    )
    monitor.report_quality_review(
        report_id=quality_report.report_id,
        quality_score=quality_report.quality_score,
        grade=quality_report.grade.value,
        passed=quality_report.passed,
        issue_count=len(quality_report.issues),
        downgraded_claim_count=len(quality_updates),
    )
    citation_report = await asyncio.to_thread(
        create_citation_report,
        session_dir=session_dir,
        task_id=task_id,
        query=query,
        plan=plan_record.plan,
        evidence=evidence,
        claims=claims,
        quality_report=quality_report,
        include_pdf=_query_requests_pdf(query),
    )
    monitor.report_citation_report_created(
        unique_evidence_count=len(citation_report.ranking.items),
        duplicate_evidence_count=citation_report.ranking.duplicate_count,
        citation_count=len(citation_report.validation.reference_numbers),
        citation_coverage=citation_report.validation.citation_coverage,
        pdf_created=citation_report.pdf_path is not None,
    )
    rule_review = evaluate_rule_review(
        quality_report=quality_report,
        citation_validation=citation_report.validation,
        policy=policy,
    )
    try:
        judge_verdict = await judge_research_report(
            query=query,
            plan=plan_record.plan,
            evidence=evidence,
            claims=claims,
            quality_report=quality_report,
            citation_validation=citation_report.validation,
            report_markdown=citation_report.markdown,
            policy=policy,
        )
    except Exception as error:
        judge_verdict = judge_error_verdict(error)
    decision = decide_quality_review(
        rule_review=rule_review,
        judge_verdict=judge_verdict,
        policy=policy,
        recovery_available=recovery_available,
    )
    review_cycle = QualityReviewCycle(
        cycle_index=cycle_index,
        quality_report_id=quality_report.report_id,
        quality_report_version=quality_report.report_version,
        evidence_count=len(evidence),
        claim_count=len(claims),
        rule_review=rule_review,
        judge_verdict=judge_verdict,
        decision=decision,
        created_at=datetime.now(timezone.utc),
    )
    monitor.report_quality_judge(
        cycle_index=cycle_index,
        rule_passed=rule_review.passed,
        judge_passed=judge_verdict.passed,
        final_passed=decision.passed,
        judge_score=judge_verdict.overall_score,
        recovery_requested=decision.should_recover,
    )
    return QualityCycleArtifacts(
        evidence=evidence,
        claims=claims,
        citation_report=citation_report,
        review_cycle=review_cycle,
    )


async def _run_quality_cycle(
    *,
    query: str,
    task_id: str,
    plan_record: ResearchPlanRecord,
    session_dir: Path,
    final_result: str | None,
    cycle_index: int,
    policy: QualityReviewPolicy,
    recovery_available: bool,
) -> QualityCycleArtifacts:
    with traced_operation(
        "quality.review_cycle",
        operation_type="quality",
        attributes={
            "quality.cycle.index": cycle_index,
            "quality.recovery.available": recovery_available,
        },
    ):
        return await _run_quality_cycle_inner(
            query=query,
            task_id=task_id,
            plan_record=plan_record,
            session_dir=session_dir,
            final_result=final_result,
            cycle_index=cycle_index,
            policy=policy,
            recovery_available=recovery_available,
        )


async def _execute_persisted_task_inner(
    *,
    query: str,
    thread_id: str,
    task_id: str,
) -> None:
    expected_session_dir = project_root / _task_output_relative(thread_id, task_id)
    runtime_started_at = datetime.now(timezone.utc)
    runtime_started_counter = time.perf_counter()
    runtime_tracker, runtime_token = start_runtime_tracking()

    def persist_runtime_artifact(status: EvaluationExecutionStatus) -> None:
        try:
            completed_at = datetime.now(timezone.utc)
            artifact = runtime_tracker.build_artifact(
                task_id=task_id,
                status=status,
                started_at=runtime_started_at,
                completed_at=completed_at,
                duration_seconds=time.perf_counter() - runtime_started_counter,
            )
            write_runtime_metrics(expected_session_dir, artifact)
            task_snapshot = task_repository.get_task(task_id)
            queue_wait_seconds = 0.0
            if task_snapshot and task_snapshot.started_at:
                queue_wait_seconds = max(
                    0.0,
                    (
                        task_snapshot.started_at - task_snapshot.queued_at
                    ).total_seconds(),
                )
            try:
                spans = trace_repository.list_spans(task_id, limit=5_000)
            except Exception as trace_metrics_error:
                spans = []
                print(f"[Metrics] Trace 聚合跳过: {trace_metrics_error}")
            performance = build_task_performance(
                runtime=artifact,
                queue_wait_seconds=queue_wait_seconds,
                spans=spans,
            )
            prometheus_metrics.record_task(performance)
            write_task_performance(expected_session_dir, performance)
            performance_repository.upsert(performance)
        except Exception as metrics_error:
            print(f"[Metrics] 运行度量写入失败: {metrics_error}")

    try:
        await asyncio.to_thread(
            task_repository.transition,
            task_id,
            TaskStatus.RUNNING,
        )
        available_sources = _available_research_sources(thread_id)
        with traced_operation(
            "research.plan",
            operation_type="planning",
            attributes={"research.source.count": len(available_sources)},
        ):
            generated_plan = await generate_research_plan(
                query=query,
                available_sources=available_sources,
            )
            with traced_operation(
                "db.mysql.research_plan.insert",
                operation_type="database",
                kind=SpanKind.CLIENT,
                attributes={
                    "db.system.name": "mysql",
                    "db.operation.name": "INSERT",
                    "db.collection.name": "research_plans",
                },
            ):
                plan_record = await asyncio.to_thread(
                    research_repository.create_plan,
                    task_id=task_id,
                    plan=generated_plan.plan,
                    generation_attempts=generated_plan.attempts,
                )
        monitor.report_research_plan(
            plan_id=plan_record.plan_id,
            subquestion_count=len(plan_record.plan.subquestions),
            generation_attempts=plan_record.generation_attempts,
        )
        result: AgentRunResult = await run_deep_agent(
            query + format_plan_for_agent(generated_plan.plan),
            thread_id,
            task_id,
        )
        policy = get_quality_review_policy()
        initial_cycle = await _run_quality_cycle(
            query=query,
            task_id=task_id,
            plan_record=plan_record,
            session_dir=result.session_dir,
            final_result=result.result_text,
            cycle_index=0,
            policy=policy,
            recovery_available=policy.max_recovery_attempts > 0,
        )
        review_cycles = [initial_cycle.review_cycle]
        recovery_record = RecoveryAttemptRecord(
            status=RecoveryStatus.NOT_NEEDED,
            attempted=False,
            evidence_count_before=len(initial_cycle.evidence),
            evidence_count_after=len(initial_cycle.evidence),
        )

        if initial_cycle.review_cycle.decision.should_recover:
            recovery_prompt = build_supplemental_retrieval_prompt(
                decision=initial_cycle.review_cycle.decision,
                policy=policy,
            )
            recovery_budget = None
            evidence_before = len(initial_cycle.evidence)
            try:
                with recovery_tool_budget(policy.max_recovery_tool_calls) as budget:
                    recovery_budget = budget
                    recovered_result = await run_deep_agent(
                        recovery_prompt,
                        thread_id,
                        task_id,
                    )
                result = recovered_result
                recovered_evidence = await asyncio.to_thread(
                    evidence_repository.list_evidence,
                    task_id,
                    limit=200,
                )
                recovery_record = RecoveryAttemptRecord(
                    status=RecoveryStatus.COMPLETED,
                    attempted=True,
                    prompt=recovery_prompt,
                    tool_call_count=recovery_budget.used_tool_calls,
                    evidence_count_before=evidence_before,
                    evidence_count_after=len(recovered_evidence),
                    new_evidence_count=max(0, len(recovered_evidence) - evidence_before),
                )
                recovered_cycle = await _run_quality_cycle(
                    query=query,
                    task_id=task_id,
                    plan_record=plan_record,
                    session_dir=result.session_dir,
                    final_result=result.result_text,
                    cycle_index=1,
                    policy=policy,
                    recovery_available=False,
                )
                review_cycles.append(recovered_cycle.review_cycle)
            except asyncio.CancelledError:
                raise
            except Exception as recovery_error:
                public_recovery_error = classify_exception(recovery_error)
                print(
                    "[QualityRecovery] 补检索失败 "
                    f"task_id={task_id} code={public_recovery_error.code} "
                    f"internal={type(recovery_error).__name__}: "
                    f"{redact_sensitive_text(recovery_error, limit=500)}"
                )
                try:
                    evidence_after = len(
                        await asyncio.to_thread(
                            evidence_repository.list_evidence,
                            task_id,
                            limit=200,
                        )
                    )
                except Exception:
                    evidence_after = evidence_before
                recovery_record = RecoveryAttemptRecord(
                    status=RecoveryStatus.FAILED,
                    attempted=True,
                    prompt=recovery_prompt,
                    tool_call_count=(
                        recovery_budget.used_tool_calls if recovery_budget else 0
                    ),
                    evidence_count_before=evidence_before,
                    evidence_count_after=evidence_after,
                    new_evidence_count=max(0, evidence_after - evidence_before),
                    error_message=public_recovery_error.message,
                )
            monitor.report_quality_recovery(
                status=recovery_record.status.value,
                tool_call_count=recovery_record.tool_call_count,
                new_evidence_count=recovery_record.new_evidence_count,
                error_message=recovery_record.error_message,
            )

        review_artifact = QualityReviewArtifact(
            task_id=task_id,
            policy=policy,
            cycles=review_cycles,
            recovery=recovery_record,
            final_passed=review_cycles[-1].decision.passed,
            created_at=datetime.now(timezone.utc),
        )
        await asyncio.to_thread(
            write_quality_review_artifact,
            result.session_dir,
            review_artifact,
        )
        persist_runtime_artifact(EvaluationExecutionStatus.SUCCEEDED)
        await _persist_artifacts(task_id, result.session_dir)
        await asyncio.to_thread(
            task_repository.transition,
            task_id,
            TaskStatus.SUCCEEDED,
            result_text=result.result_text,
        )
    except asyncio.CancelledError:
        try:
            persist_runtime_artifact(EvaluationExecutionStatus.CANCELLED)
            await asyncio.shield(_persist_artifacts(task_id, expected_session_dir))
            await asyncio.shield(
                asyncio.to_thread(task_repository.cancel_if_active, task_id)
            )
        except Exception as persistence_error:
            print(f"[TaskStore] 取消状态持久化失败: {persistence_error}")
        raise
    except Exception as error:
        public_error = classify_exception(error)
        print(
            "[Task] 执行失败 "
            f"task_id={task_id} code={public_error.code} "
            f"internal={type(error).__name__}: {redact_sensitive_text(error, limit=500)}"
        )
        try:
            persist_runtime_artifact(EvaluationExecutionStatus.FAILED)
            await _persist_artifacts(task_id, expected_session_dir)
            await asyncio.to_thread(
                task_repository.transition,
                task_id,
                TaskStatus.FAILED,
                error_code=public_error.code,
                error_message=public_error.message,
            )
        except Exception as persistence_error:
            print(f"[TaskStore] 失败状态持久化失败: {persistence_error}")
    finally:
        reset_runtime_tracking(runtime_token)


async def _execute_persisted_task(
    *,
    query: str,
    thread_id: str,
    task_id: str,
) -> None:
    """为单次持久化任务建立根 Span，并从最终状态标记成功/失败。"""

    prometheus_metrics.task_started()
    try:
        with task_trace(task_id, thread_id) as root_span:
            try:
                await _execute_persisted_task_inner(
                    query=query,
                    thread_id=thread_id,
                    task_id=task_id,
                )
            finally:
                try:
                    record = await asyncio.to_thread(task_repository.get_task, task_id)
                    if record is not None:
                        root_span.set_attribute("task.status", record.status.value)
                        if record.status == TaskStatus.FAILED:
                            root_span.set_status(
                                Status(
                                    StatusCode.ERROR,
                                    record.error_code or "task_failed",
                                )
                            )
                        elif record.status == TaskStatus.SUCCEEDED:
                            root_span.set_status(Status(StatusCode.OK))
                except Exception as trace_status_error:
                    print(f"[Tracing] 无法读取任务终态: {trace_status_error}")
    finally:
        prometheus_metrics.task_finished()


async def _ensure_cancelled(task_id: str) -> None:
    try:
        await asyncio.to_thread(task_repository.cancel_if_active, task_id)
    except Exception as error:
        print(f"[TaskStore] 补偿取消状态失败: {error}")


def _forget_task(task_id: str, thread_id: str, finished: asyncio.Task[None]) -> None:
    handle = active_tasks.get(task_id)
    if handle and handle.asyncio_task is finished:
        active_tasks.pop(task_id, None)
    if active_task_by_thread.get(thread_id) == task_id:
        active_task_by_thread.pop(thread_id, None)
    if finished.cancelled():
        asyncio.create_task(_ensure_cancelled(task_id))


async def _cancel_active_handle(handle: ActiveTask) -> str:
    await asyncio.to_thread(task_repository.request_cancellation, handle.task_id)
    handle.asyncio_task.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(handle.asyncio_task), timeout=1.0)
    except asyncio.CancelledError:
        return "cancelled"
    except asyncio.TimeoutError:
        return "cancelling"
    return "cancelled"


@app.get("/health")
async def health_check():
    """返回服务、模型、外部集成和任务持久化状态，不暴露密钥。"""

    try:
        llm = get_llm_settings()
        return {
            "status": "healthy",
            "llm": llm,
            "integrations": {
                "tavily_configured": is_configured_value(
                    os.getenv("TAVILY_API_KEY")
                ),
                "ragflow_configured": all(
                    is_configured_value(value)
                    for value in (
                        os.getenv("RAGFLOW_API_URL"),
                        os.getenv("RAGFLOW_API_KEY"),
                    )
                ),
            },
            "task_store": {
                "configured": getattr(app.state, "task_store_ready", False),
                "backend": "mysql",
            },
            "evidence_store": {
                "configured": getattr(app.state, "evidence_store_ready", False),
                "backend": "mysql",
            },
            "research_store": {
                "configured": getattr(app.state, "research_store_ready", False),
                "backend": "mysql",
            },
            "quality_store": {
                "configured": getattr(app.state, "quality_store_ready", False),
                "backend": "mysql",
            },
            "trace_store": {
                "configured": getattr(app.state, "trace_store_ready", False),
                "backend": "mysql",
                "format": "opentelemetry",
            },
            "performance_store": {
                "configured": getattr(
                    app.state, "performance_store_ready", False
                ),
                "backend": "mysql",
                "prometheus_endpoint": "/metrics",
            },
        }
    except LLMConfigurationError as exc:
        return {
            "status": "degraded",
            "llm": {"provider": "deepseek", "configured": False},
            "message": str(exc),
            "task_store": {
                "configured": getattr(app.state, "task_store_ready", False),
                "backend": "mysql",
            },
            "evidence_store": {
                "configured": getattr(app.state, "evidence_store_ready", False),
                "backend": "mysql",
            },
            "research_store": {
                "configured": getattr(app.state, "research_store_ready", False),
                "backend": "mysql",
            },
            "quality_store": {
                "configured": getattr(app.state, "quality_store_ready", False),
                "backend": "mysql",
            },
            "trace_store": {
                "configured": getattr(app.state, "trace_store_ready", False),
                "backend": "mysql",
                "format": "opentelemetry",
            },
            "performance_store": {
                "configured": getattr(
                    app.state, "performance_store_ready", False
                ),
                "backend": "mysql",
                "prometheus_endpoint": "/metrics",
            },
        }


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics_endpoint() -> Response:
    """返回 Prometheus 文本格式；不包含 task_id 等高基数标签。"""

    body, content_type = prometheus_metrics.render()
    return Response(content=body, media_type=content_type)


@app.post("/api/task")
async def run_task(request: TaskRequest):
    """持久化 queued 任务并立即交给当前进程的异步执行器。"""

    try:
        validate_llm_configuration()
    except LLMConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    await _require_task_store()

    query_text = request.query.strip()
    if not query_text:
        raise HTTPException(status_code=422, detail="任务内容不能为空")
    thread_id = _validate_thread_id(request.thread_id or str(uuid.uuid4()))

    old_task_id = active_task_by_thread.get(thread_id)
    old_handle = active_tasks.get(old_task_id) if old_task_id else None
    if old_handle and not old_handle.asyncio_task.done():
        await asyncio.to_thread(
            task_repository.request_cancellation,
            old_handle.task_id,
        )
        old_handle.asyncio_task.cancel()

    task_id = str(uuid.uuid4())
    task_record = await asyncio.to_thread(
        task_repository.create_task,
        task_id=task_id,
        thread_id=thread_id,
        query_text=query_text,
        output_dir=_task_output_relative(thread_id, task_id),
    )

    background_task = asyncio.create_task(
        _execute_persisted_task(
            query=query_text,
            thread_id=thread_id,
            task_id=task_id,
        )
    )
    handle = ActiveTask(task_id, thread_id, background_task)
    active_tasks[task_id] = handle
    active_task_by_thread[thread_id] = task_id
    background_task.add_done_callback(
        lambda finished: _forget_task(task_id, thread_id, finished)
    )

    return _serialize_task(task_record)


@app.get("/api/tasks")
async def list_tasks(
    thread_id: str | None = Query(default=None, max_length=64),
    status: TaskStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
):
    """按会话或状态查询最近任务，刷新页面和服务重启后仍可读取。"""

    await _require_task_store()
    if thread_id is not None:
        _validate_thread_id(thread_id)
    try:
        records = await asyncio.to_thread(
            task_repository.list_tasks,
            thread_id=thread_id,
            status=status,
            limit=limit,
        )
    except TaskRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return {"tasks": [_serialize_task(record) for record in records]}


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str):
    """查询单个任务的状态、失败原因、结果和产物。"""

    await _require_task_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    artifacts = await asyncio.to_thread(task_repository.list_artifacts, task_id)
    return _serialize_task(record, artifacts)


@app.get("/api/tasks/{task_id}/artifacts")
async def get_task_artifacts(task_id: str):
    await _require_task_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    artifacts = await asyncio.to_thread(task_repository.list_artifacts, task_id)
    return {"task_id": task_id, "artifacts": [_serialize_artifact(a) for a in artifacts]}


@app.get("/api/tasks/{task_id}/evidence")
async def get_task_evidence(
    task_id: str,
    source_type: EvidenceSourceType | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
):
    """返回任务的结构化证据包；M2-2 将由工具执行过程自动写入。"""

    await _require_task_store()
    await _require_evidence_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        evidence = await asyncio.to_thread(
            evidence_repository.list_evidence,
            task_id,
            source_type=source_type,
            limit=limit,
        )
    except EvidenceRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return {
        "task_id": task_id,
        "evidence": [_serialize_evidence(item) for item in evidence],
    }


@app.get("/api/tasks/{task_id}/plan")
async def get_task_plan(task_id: str):
    """返回任务执行前通过校验并持久化的最新研究计划。"""

    await _require_task_store()
    await _require_research_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        plan = await asyncio.to_thread(research_repository.get_latest_plan, task_id)
    except ResearchRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if plan is None:
        raise HTTPException(status_code=404, detail="任务尚未生成研究计划")
    return _serialize_plan(plan)


@app.get("/api/tasks/{task_id}/claims")
async def get_task_claims(
    task_id: str,
    claim_type: ClaimType | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
):
    """返回事实、推断和建议，以及每条结论关联的证据 ID。"""

    await _require_task_store()
    await _require_evidence_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        claims = await asyncio.to_thread(
            evidence_repository.list_claims,
            task_id,
            claim_type=claim_type,
            limit=limit,
        )
    except EvidenceRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return {
        "task_id": task_id,
        "claims": [_serialize_claim(item) for item in claims],
    }


@app.get("/api/tasks/{task_id}/quality")
async def get_task_quality(task_id: str):
    """返回最新质量分数、问题、分项指标和 Claim 降级审计记录。"""

    await _require_task_store()
    await _require_quality_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        quality_report = await asyncio.to_thread(
            quality_repository.get_latest_report,
            task_id,
        )
    except QualityRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if quality_report is None:
        raise HTTPException(status_code=404, detail="任务尚未生成质量报告")
    return quality_report.model_dump(mode="json")


@app.get("/api/tasks/{task_id}/citation-report")
async def get_task_citation_report(task_id: str):
    """返回 M2-4 引用完整性、去重统计和编号到 Evidence 的映射。"""

    await _require_task_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not record.output_dir:
        raise HTTPException(status_code=404, detail="任务尚未生成引用报告")
    manifest_path = (project_root / record.output_dir / "citation_report.json").resolve()
    if not manifest_path.is_relative_to(output_dir.resolve()):
        raise HTTPException(status_code=500, detail="任务产物路径非法")
    if not manifest_path.is_file():
        raise HTTPException(status_code=404, detail="任务尚未生成引用报告")
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=500, detail="引用报告元数据损坏") from error


@app.get("/api/tasks/{task_id}/runtime-metrics")
async def get_task_runtime_metrics(task_id: str):
    """返回 M3-2 任务耗时、Token、工具调用和可选成本估算。"""

    await _require_task_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not record.output_dir:
        raise HTTPException(status_code=404, detail="任务尚未生成运行度量")
    metrics_path = (project_root / record.output_dir / "runtime_metrics.json").resolve()
    if not metrics_path.is_relative_to(output_dir.resolve()):
        raise HTTPException(status_code=500, detail="任务产物路径非法")
    if not metrics_path.is_file():
        raise HTTPException(status_code=404, detail="任务尚未生成运行度量")
    try:
        return RuntimeMetricsArtifact.model_validate_json(
            metrics_path.read_text(encoding="utf-8")
        ).model_dump(mode="json")
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=500, detail="运行度量元数据损坏") from error


@app.get("/api/tasks/{task_id}/trace")
async def get_task_trace(
    task_id: str,
    limit: int = Query(default=2_000, ge=1, le=5_000),
):
    """按 task_id 返回 OpenTelemetry 父子调用树、步骤耗时和错误状态。"""

    await _require_task_store()
    await _require_trace_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        spans = await asyncio.to_thread(
            trace_repository.list_spans,
            task_id,
            limit=limit,
        )
    except TraceRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return build_task_trace_report(task_id, spans).model_dump(mode="json")


@app.get("/api/tasks/{task_id}/performance")
async def get_task_performance(task_id: str):
    """返回单任务可跨重启查询的 Token、成本、延迟与工具错误快照。"""

    await _require_task_store()
    await _require_performance_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        performance = await asyncio.to_thread(performance_repository.get, task_id)
    except PerformanceRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if performance is None:
        raise HTTPException(status_code=404, detail="任务尚未生成性能指标")
    return performance.model_dump(mode="json")


@app.get("/api/metrics/summary")
async def get_performance_summary(
    hours: int = Query(default=24, ge=1, le=24 * 30),
    limit: int = Query(default=10_000, ge=1, le=10_000),
):
    """聚合指定时间窗口内的历史任务成本、P50/P95 和工具错误。"""

    await _require_performance_store()
    window_started_at = datetime.now(timezone.utc) - timedelta(hours=hours)
    try:
        records = await asyncio.to_thread(
            performance_repository.list_since,
            window_started_at,
            limit=limit,
        )
    except PerformanceRepositoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return summarize_performance(
        records,
        window_started_at=window_started_at,
    ).model_dump(mode="json")


@app.get("/api/tasks/{task_id}/quality-review")
async def get_task_quality_review(task_id: str):
    """返回 M3-3 规则审查、LLM Judge 与最多一次补检索的完整审计记录。"""

    await _require_task_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not record.output_dir:
        raise HTTPException(status_code=404, detail="任务尚未生成质量审查记录")
    review_path = (project_root / record.output_dir / "quality_review.json").resolve()
    if not review_path.is_relative_to(output_dir.resolve()):
        raise HTTPException(status_code=500, detail="任务产物路径非法")
    if not review_path.is_file():
        raise HTTPException(status_code=404, detail="任务尚未生成质量审查记录")
    try:
        return QualityReviewArtifact.model_validate_json(
            review_path.read_text(encoding="utf-8")
        ).model_dump(mode="json")
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=500, detail="质量审查元数据损坏") from error


async def _cancel_by_task_id(task_id: str) -> dict[str, object]:
    await _require_task_store()
    record = await asyncio.to_thread(task_repository.get_task, task_id)
    if record is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if record.status in TERMINAL_STATUSES:
        return _serialize_task(record)

    handle = active_tasks.get(task_id)
    if handle and not handle.asyncio_task.done():
        response_status = await _cancel_active_handle(handle)
        updated = await asyncio.to_thread(task_repository.get_task, task_id)
        payload = _serialize_task(updated or record)
        payload["cancel_status"] = response_status
        return payload

    updated = await asyncio.to_thread(task_repository.cancel_if_active, task_id)
    return _serialize_task(updated)


@app.post("/api/tasks/{task_id}/cancel")
async def cancel_task_by_id(task_id: str):
    """按独立 task_id 取消任务。"""

    return await _cancel_by_task_id(task_id)


@app.post("/api/task/{identifier}/cancel")
async def cancel_task_compatibility(identifier: str):
    """兼容旧前端：identifier 可以是 task_id，也可以是 thread_id。"""

    if identifier in active_tasks:
        return await _cancel_by_task_id(identifier)
    active_task_id = active_task_by_thread.get(identifier)
    if active_task_id:
        return await _cancel_by_task_id(active_task_id)

    await _require_task_store()
    direct = await asyncio.to_thread(task_repository.get_task, identifier)
    if direct:
        return await _cancel_by_task_id(identifier)
    records = await asyncio.to_thread(
        task_repository.list_tasks,
        thread_id=identifier,
        limit=1,
    )
    if not records:
        raise HTTPException(status_code=404, detail="任务不存在")
    return await _cancel_by_task_id(records[0].task_id)


@app.post("/api/upload")
async def upload_files(files: List[UploadFile] = File(...), thread_id: str = Form(...)):
    """按 thread_id 暂存上传文件，后续每次任务复制到独立 task 目录。"""

    safe_thread_id = _validate_thread_id(thread_id)
    target_dir = updated_dir / f"session_{safe_thread_id}"
    target_dir.mkdir(parents=True, exist_ok=True)

    saved_files = []
    for file in files:
        file_path = target_dir / file.filename
        with file_path.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        saved_files.append(file.filename)
    return {"status": "uploaded", "files": saved_files}


@app.get("/api/download")
async def download_file(path: str):
    try:
        requested = Path(path)
        abs_path = (
            requested.resolve()
            if requested.is_absolute()
            else (project_root / requested).resolve()
        )
        output_abs = output_dir.resolve()
        if not abs_path.is_relative_to(output_abs):
            raise HTTPException(status_code=403, detail="只能下载任务输出文件")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="文件路径参数无效") from None
    if not abs_path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(abs_path, filename=abs_path.name)


@app.get("/api/files")
async def list_files(path: str):
    try:
        requested = Path(path)
        abs_path = (
            requested.resolve()
            if requested.is_absolute()
            else (project_root / requested).resolve()
        )
        output_abs = output_dir.resolve()
        if not abs_path.is_relative_to(output_abs):
            raise HTTPException(status_code=403, detail="只能访问任务输出目录")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="目录路径参数无效") from None
    if not abs_path.exists():
        return {"files": []}

    files = []
    try:
        for file_path in abs_path.rglob("*"):
            if file_path.is_file():
                stat = file_path.stat()
                files.append(
                    {
                        "name": file_path.name,
                        "type": "file",
                        "path": file_path.resolve().relative_to(project_root.resolve()).as_posix(),
                        "size": stat.st_size,
                        "mtime": stat.st_mtime,
                    }
                )
    except Exception:
        raise HTTPException(status_code=500, detail="输出文件列表读取失败") from None
    files.sort(key=lambda item: item.get("mtime", 0), reverse=True)
    return {"files": files}


@app.websocket("/ws/{thread_id}")
async def websocket_endpoint(websocket: WebSocket, thread_id: str):
    if not THREAD_ID_PATTERN.fullmatch(thread_id):
        await websocket.close(code=1008, reason="thread_id 格式非法")
        return
    await manager.connect(websocket, thread_id)
    try:
        while True:
            data = await websocket.receive_text()
            await websocket.send_json(
                {"type": "pong", "message": f"服务端已收到: {data}"}
            )
    except WebSocketDisconnect:
        manager.disconnect(websocket, thread_id)
    except Exception as error:
        print(f"[WebSocket] 连接异常: {error}")
        manager.disconnect(websocket, thread_id)


if __name__ == "__main__":
    uvicorn.run("app.api.server:app", host="0.0.0.0", port=8000, reload=True)
