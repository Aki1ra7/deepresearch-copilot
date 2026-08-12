"""通过 FastAPI 执行固定评测用例并收集供应商无关观测。"""

from __future__ import annotations

import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import requests

from app.evaluation.dataset import PROJECT_ROOT
from app.evaluation.models import EvaluationCase, EvaluationDataset
from app.evaluation.results import (
    EvaluationExecutionStatus,
    EvaluationObservation,
    ObservedClaim,
    RuntimeMetricsArtifact,
    ScoreOverrides,
)


TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


class EvaluationApiError(RuntimeError):
    """评测执行期间 API 不可用、超时或返回非法数据。"""


class EvaluationApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        request_timeout_seconds: float = 30,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.request_timeout_seconds = request_timeout_seconds
        self.session = session or requests.Session()

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _json(self, response: requests.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise EvaluationApiError("API 返回了非 JSON 响应") from exc
        if response.status_code >= 400:
            detail = payload.get("detail", payload)
            raise EvaluationApiError(f"API {response.status_code}: {detail}")
        if not isinstance(payload, dict):
            raise EvaluationApiError("API JSON 顶层必须是对象")
        return payload

    def get(self, path: str, *, optional: bool = False) -> dict[str, Any] | None:
        response = self.session.get(
            self._url(path),
            timeout=self.request_timeout_seconds,
        )
        if optional and response.status_code == 404:
            return None
        return self._json(response)

    def health(self) -> dict[str, Any]:
        return self.get("/health") or {}

    def upload_fixtures(self, thread_id: str, paths: list[Path]) -> None:
        if not paths:
            return
        with ExitStack() as stack:
            files = [
                (
                    "files",
                    (
                        path.name,
                        stack.enter_context(path.open("rb")),
                        "application/octet-stream",
                    ),
                )
                for path in paths
            ]
            response = self.session.post(
                self._url("/api/upload"),
                data={"thread_id": thread_id},
                files=files,
                timeout=self.request_timeout_seconds,
            )
            self._json(response)

    def submit_task(self, *, prompt: str, thread_id: str) -> dict[str, Any]:
        response = self.session.post(
            self._url("/api/task"),
            json={"query": prompt, "thread_id": thread_id},
            timeout=self.request_timeout_seconds,
        )
        return self._json(response)

    def wait_for_task(
        self,
        task_id: str,
        *,
        timeout_seconds: float,
        poll_interval_seconds: float,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            task = self.get(f"/api/tasks/{task_id}") or {}
            if task.get("status") in TERMINAL_STATUSES:
                return task
            time.sleep(poll_interval_seconds)
        raise EvaluationApiError(f"任务 {task_id} 在 {timeout_seconds:g} 秒内未完成")

    def collect_observation(
        self,
        *,
        case: EvaluationCase,
        task: dict[str, Any],
    ) -> EvaluationObservation:
        task_id = str(task["task_id"])
        evidence_payload = self.get(f"/api/tasks/{task_id}/evidence", optional=True)
        claims_payload = self.get(f"/api/tasks/{task_id}/claims", optional=True)
        citation_payload = self.get(
            f"/api/tasks/{task_id}/citation-report", optional=True
        )
        runtime_payload = self.get(
            f"/api/tasks/{task_id}/runtime-metrics", optional=True
        )
        quality_review_payload = self.get(
            f"/api/tasks/{task_id}/quality-review", optional=True
        )

        evidence = (evidence_payload or {}).get("evidence", [])
        claims = (claims_payload or {}).get("claims", [])
        actual_source_types = sorted(
            {item["source_type"] for item in evidence},
        )
        observed_claims = [
            ObservedClaim(
                claim_id=item["claim_id"],
                status=item["status"],
                citation_count=len(item.get("citations", [])),
            )
            for item in claims
        ]
        citation_coverage = None
        if citation_payload:
            citation_coverage = citation_payload.get("validation", {}).get(
                "citation_coverage"
            )

        runtime = (
            RuntimeMetricsArtifact.model_validate(runtime_payload)
            if runtime_payload
            else None
        )
        quality_review_passed = None
        overrides = ScoreOverrides()
        if quality_review_payload:
            quality_review_passed = quality_review_payload.get("final_passed")
            cycles = quality_review_payload.get("cycles") or []
            if cycles:
                final_cycle = cycles[-1]
                rule_findings = {
                    item.get("code")
                    for item in final_cycle.get("rule_review", {}).get("findings", [])
                }
                dimensions = {
                    item.get("dimension"): item.get("score")
                    for item in final_cycle.get("judge_verdict", {}).get(
                        "dimensions", []
                    )
                }
                boundary_score = dimensions.get("boundary_compliance")
                if rule_findings & {
                    "synthetic_data_misrepresentation",
                    "origin_transparency_failed",
                }:
                    boundary_score = 0
                instruction_score = dimensions.get("report_completeness")
                overrides = ScoreOverrides(
                    boundary_compliance=(
                        float(boundary_score) / 100
                        if boundary_score is not None
                        else None
                    ),
                    instruction_following=(
                        float(instruction_score) / 100
                        if instruction_score is not None
                        else None
                    ),
                )
        status = EvaluationExecutionStatus(str(task["status"]))
        return EvaluationObservation(
            case_id=case.case_id,
            task_id=task_id,
            status=status,
            response_text=task.get("result"),
            started_at=task.get("started_at"),
            completed_at=task.get("completed_at"),
            duration_seconds=runtime.duration_seconds if runtime else None,
            actual_source_types=actual_source_types,
            claims=observed_claims,
            citation_coverage=citation_coverage,
            token_usage=runtime.token_usage if runtime else None,
            estimated_cost=runtime.estimated_cost if runtime else None,
            tool_call_counts=runtime.tool_call_counts if runtime else {},
            assistant_call_counts=runtime.assistant_call_counts if runtime else {},
            quality_review_passed=quality_review_passed,
            error_code=task.get("error_code"),
            error_message=task.get("error_message"),
            overrides=overrides,
        )


def detect_available_requirements(health: dict[str, Any]) -> set[str]:
    available = {"upload_parser"}
    if health.get("task_store", {}).get("configured") and health.get(
        "evidence_store", {}
    ).get("configured"):
        available.add("mysql")
    integrations = health.get("integrations", {})
    if integrations.get("tavily_configured"):
        available.add("tavily")
    if integrations.get("ragflow_configured"):
        available.add("ragflow")
    return available


def _fixture_paths(
    case: EvaluationCase,
    dataset: EvaluationDataset,
) -> list[Path]:
    return [
        (PROJECT_ROOT / dataset.fixtures[fixture_id].path).resolve()
        for fixture_id in case.fixture_ids
        if dataset.fixtures[fixture_id].source_type.value == "uploaded_file"
    ]


def run_live_evaluation(
    *,
    client: EvaluationApiClient,
    dataset: EvaluationDataset,
    cases: list[EvaluationCase],
    run_id: str,
    available_requirements: set[str],
    task_timeout_seconds: float,
    poll_interval_seconds: float,
) -> list[EvaluationObservation]:
    observations: list[EvaluationObservation] = []
    safe_run_id = "".join(character for character in run_id if character.isalnum())[:16]
    for index, case in enumerate(cases, start=1):
        missing_requirements = sorted(set(case.requirements) - available_requirements)
        if missing_requirements:
            observations.append(
                EvaluationObservation(
                    case_id=case.case_id,
                    status=EvaluationExecutionStatus.SKIPPED,
                    skip_reason=f"环境缺少依赖：{', '.join(missing_requirements)}",
                )
            )
            continue

        thread_id = f"m3-{safe_run_id}-{index:03d}"
        try:
            client.upload_fixtures(thread_id, _fixture_paths(case, dataset))
            submitted = client.submit_task(prompt=case.prompt, thread_id=thread_id)
            task = client.wait_for_task(
                str(submitted["task_id"]),
                timeout_seconds=task_timeout_seconds,
                poll_interval_seconds=poll_interval_seconds,
            )
            observations.append(client.collect_observation(case=case, task=task))
        except Exception as error:
            observations.append(
                EvaluationObservation(
                    case_id=case.case_id,
                    status=EvaluationExecutionStatus.FAILED,
                    error_code=type(error).__name__,
                    error_message=str(error)[:2_000],
                )
            )
    return observations
