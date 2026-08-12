"""M3-4 回归基线创建、可比性检查和退化判定。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from app.evaluation.regression_models import (
    CaseRegressionResult,
    MetricDirection,
    MetricRegressionResult,
    RegressionBaselineArtifact,
    RegressionBaselineScope,
    RegressionFinding,
    RegressionFindingSeverity,
    RegressionGatePolicy,
    RegressionGateReport,
    RegressionGateStatus,
)
from app.evaluation.results import EvaluationRunReport, EvaluationSummary


def evaluation_report_digest(report: EvaluationRunReport) -> str:
    payload = json.dumps(
        report.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def create_regression_baseline(
    *,
    report: EvaluationRunReport,
    baseline_id: str,
    scope: RegressionBaselineScope,
    notes: str | None = None,
    created_at: datetime | None = None,
) -> RegressionBaselineArtifact:
    if not report.results:
        raise ValueError("不能从空评测报告创建回归基线")
    return RegressionBaselineArtifact(
        baseline_id=baseline_id,
        scope=scope,
        source_report_sha256=evaluation_report_digest(report),
        created_at=created_at or datetime.now(timezone.utc),
        notes=notes,
        report=report,
    )


def _finding(
    code: str,
    message: str,
    *,
    severity: RegressionFindingSeverity = RegressionFindingSeverity.ERROR,
    metric: str | None = None,
    case_id: str | None = None,
) -> RegressionFinding:
    return RegressionFinding(
        code=code,
        severity=severity,
        message=message,
        metric=metric,
        case_id=case_id,
    )


def _same_temperature(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return left is right
    return abs(left - right) <= 1e-9


def _compatibility_findings(
    baseline: EvaluationRunReport,
    candidate: EvaluationRunReport,
    policy: RegressionGatePolicy,
) -> list[RegressionFinding]:
    findings: list[RegressionFinding] = []
    if policy.require_same_dataset and (
        baseline.dataset_id != candidate.dataset_id
        or baseline.dataset_version != candidate.dataset_version
    ):
        findings.append(
            _finding(
                "dataset_mismatch",
                "基线与候选报告的评测集 ID 或版本不一致。",
            )
        )

    baseline_fingerprint = baseline.config.dataset_fingerprint
    candidate_fingerprint = candidate.config.dataset_fingerprint
    if policy.require_dataset_fingerprint:
        if not baseline_fingerprint or not candidate_fingerprint:
            findings.append(
                _finding(
                    "dataset_fingerprint_missing",
                    "基线和候选报告都必须记录完整评测输入指纹。",
                )
            )
        elif baseline_fingerprint != candidate_fingerprint:
            findings.append(
                _finding(
                    "dataset_fingerprint_mismatch",
                    "评测集、附件或 SQL 种子数据内容已变化。",
                )
            )

    if policy.require_same_model and (
        baseline.config.provider != candidate.config.provider
        or baseline.config.model != candidate.config.model
    ):
        findings.append(
            _finding(
                "model_mismatch",
                "基线与候选报告的模型供应商或模型名不一致。",
            )
        )
    if policy.require_same_temperature and not _same_temperature(
        baseline.config.temperature,
        candidate.config.temperature,
    ):
        findings.append(
            _finding(
                "temperature_mismatch",
                "基线与候选报告的模型 temperature 不一致。",
            )
        )

    baseline_cases = {item.case_id for item in baseline.results}
    candidate_cases = {item.case_id for item in candidate.results}
    if policy.require_exact_case_set and baseline_cases != candidate_cases:
        missing = sorted(baseline_cases - candidate_cases)
        extra = sorted(candidate_cases - baseline_cases)
        findings.append(
            _finding(
                "case_set_mismatch",
                f"用例集不一致；缺少={missing}，额外={extra}。",
            )
        )

    for label, report in (("基线", baseline), ("候选", candidate)):
        summary = report.summary
        if summary.total_case_count < policy.min_total_case_count:
            findings.append(
                _finding(
                    f"{label}_total_case_count_insufficient",
                    f"{label}报告仅包含 {summary.total_case_count} 条用例，"
                    f"低于政策要求 {policy.min_total_case_count}。",
                )
            )
        if summary.executed_case_count < policy.min_executed_case_count:
            findings.append(
                _finding(
                    f"{label}_executed_case_count_insufficient",
                    f"{label}报告仅执行 {summary.executed_case_count} 条用例，"
                    f"低于政策要求 {policy.min_executed_case_count}。",
                )
            )
        if summary.skipped_case_count > policy.max_skipped_case_count:
            findings.append(
                _finding(
                    f"{label}_skipped_case_count_exceeded",
                    f"{label}报告跳过 {summary.skipped_case_count} 条用例，"
                    f"超过政策上限 {policy.max_skipped_case_count}。",
                )
            )
    return findings


def _relative_change(baseline: float, candidate: float) -> float | None:
    return (candidate - baseline) / abs(baseline) if baseline else None


def _higher_is_better(
    *,
    metric: str,
    baseline: float | None,
    candidate: float | None,
    allowed_drop: float,
) -> tuple[MetricRegressionResult, RegressionFinding | None]:
    if baseline is None:
        return (
            MetricRegressionResult(
                metric=metric,
                direction=MetricDirection.HIGHER_IS_BETTER,
                baseline_value=None,
                candidate_value=candidate,
                absolute_delta=None,
                relative_change=None,
                allowed_change=allowed_drop,
                evaluated=False,
                passed=True,
            ),
            None,
        )
    if candidate is None:
        return (
            MetricRegressionResult(
                metric=metric,
                direction=MetricDirection.HIGHER_IS_BETTER,
                baseline_value=baseline,
                candidate_value=None,
                absolute_delta=None,
                relative_change=None,
                allowed_change=allowed_drop,
                evaluated=True,
                passed=False,
            ),
            _finding(
                "regression_metric_missing",
                f"候选报告缺少基线已具备的指标 {metric}。",
                metric=metric,
            ),
        )
    delta = candidate - baseline
    passed = baseline - candidate <= allowed_drop + 1e-12
    result = MetricRegressionResult(
        metric=metric,
        direction=MetricDirection.HIGHER_IS_BETTER,
        baseline_value=baseline,
        candidate_value=candidate,
        absolute_delta=round(delta, 8),
        relative_change=_relative_change(baseline, candidate),
        allowed_change=allowed_drop,
        evaluated=True,
        passed=passed,
    )
    finding = None
    if not passed:
        finding = _finding(
            "quality_metric_regression",
            f"{metric} 从 {baseline:g} 降至 {candidate:g}，"
            f"降幅超过允许值 {allowed_drop:g}。",
            metric=metric,
        )
    return result, finding


def _lower_is_better(
    *,
    metric: str,
    baseline: float | None,
    candidate: float | None,
    allowed_ratio: float,
    minimum_increase: float,
) -> tuple[MetricRegressionResult, RegressionFinding | None]:
    if baseline is None:
        return (
            MetricRegressionResult(
                metric=metric,
                direction=MetricDirection.LOWER_IS_BETTER,
                baseline_value=None,
                candidate_value=candidate,
                absolute_delta=None,
                relative_change=None,
                allowed_change=allowed_ratio,
                evaluated=False,
                passed=True,
            ),
            None,
        )
    if candidate is None:
        return (
            MetricRegressionResult(
                metric=metric,
                direction=MetricDirection.LOWER_IS_BETTER,
                baseline_value=baseline,
                candidate_value=None,
                absolute_delta=None,
                relative_change=None,
                allowed_change=allowed_ratio,
                evaluated=True,
                passed=False,
            ),
            _finding(
                "regression_metric_missing",
                f"候选报告缺少基线已具备的指标 {metric}。",
                metric=metric,
            ),
        )
    delta = candidate - baseline
    ratio = _relative_change(baseline, candidate)
    passed = delta <= minimum_increase or (
        ratio is not None and ratio <= allowed_ratio
    )
    result = MetricRegressionResult(
        metric=metric,
        direction=MetricDirection.LOWER_IS_BETTER,
        baseline_value=baseline,
        candidate_value=candidate,
        absolute_delta=round(delta, 8),
        relative_change=ratio,
        allowed_change=allowed_ratio,
        evaluated=True,
        passed=passed,
    )
    finding = None
    if not passed:
        finding = _finding(
            "resource_metric_regression",
            f"{metric} 从 {baseline:g} 上升至 {candidate:g}，"
            f"增幅超过 {allowed_ratio:.1%}且绝对增量超过 {minimum_increase:g}。",
            metric=metric,
        )
    return result, finding


def _average_tokens(summary: EvaluationSummary) -> float | None:
    if not summary.executed_case_count or not summary.token_coverage_rate:
        return None
    covered = round(summary.executed_case_count * summary.token_coverage_rate)
    return summary.total_tokens / covered if covered else None


def compare_evaluation_reports(
    *,
    baseline: RegressionBaselineArtifact,
    candidate: EvaluationRunReport,
    policy: RegressionGatePolicy,
    gate_id: str | None = None,
    created_at: datetime | None = None,
) -> RegressionGateReport:
    baseline_report = baseline.report
    compatibility = _compatibility_findings(baseline_report, candidate, policy)
    if compatibility:
        return RegressionGateReport(
            gate_id=gate_id or "gate-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            baseline_id=baseline.baseline_id,
            baseline_run_id=baseline_report.run_id,
            candidate_run_id=candidate.run_id,
            policy=policy,
            status=RegressionGateStatus.INCOMPARABLE,
            comparable=False,
            passed=False,
            findings=compatibility,
            created_at=created_at or datetime.now(timezone.utc),
        )

    findings: list[RegressionFinding] = []
    baseline_summary = baseline_report.summary
    candidate_summary = candidate.summary
    for metric, value, minimum in (
        (
            "quality_review_coverage_rate",
            candidate_summary.quality_review_coverage_rate,
            policy.min_quality_review_coverage,
        ),
        ("token_coverage_rate", candidate_summary.token_coverage_rate, policy.min_token_coverage),
    ):
        actual = value or 0.0
        if actual < minimum:
            findings.append(
                _finding(
                    "metric_coverage_below_floor",
                    f"{metric} 为 {actual:.1%}，低于政策底线 {minimum:.1%}。",
                    metric=metric,
                )
            )

    metric_results: list[MetricRegressionResult] = []
    higher_specs = (
        (
            "task_success_rate",
            baseline_summary.task_success_rate,
            candidate_summary.task_success_rate,
            policy.max_task_success_rate_drop,
        ),
        (
            "system_completion_rate",
            baseline_summary.system_completion_rate,
            candidate_summary.system_completion_rate,
            policy.max_system_completion_rate_drop,
        ),
        (
            "average_score",
            baseline_summary.average_score,
            candidate_summary.average_score,
            policy.max_average_score_drop,
        ),
        (
            "average_fact_accuracy",
            baseline_summary.average_fact_accuracy,
            candidate_summary.average_fact_accuracy,
            policy.max_fact_accuracy_drop,
        ),
        (
            "average_citation_coverage",
            baseline_summary.average_citation_coverage,
            candidate_summary.average_citation_coverage,
            policy.max_citation_coverage_drop,
        ),
        (
            "tool_selection_accuracy",
            baseline_summary.tool_selection_accuracy,
            candidate_summary.tool_selection_accuracy,
            policy.max_tool_selection_accuracy_drop,
        ),
        (
            "quality_review_pass_rate",
            baseline_summary.quality_review_pass_rate,
            candidate_summary.quality_review_pass_rate,
            policy.max_quality_review_pass_rate_drop,
        ),
    )
    for metric, baseline_value, candidate_value, allowed_drop in higher_specs:
        result, finding = _higher_is_better(
            metric=metric,
            baseline=baseline_value,
            candidate=candidate_value,
            allowed_drop=allowed_drop,
        )
        metric_results.append(result)
        if finding:
            findings.append(finding)

    lower_specs = (
        (
            "p95_latency_seconds",
            baseline_summary.p95_latency_seconds,
            candidate_summary.p95_latency_seconds,
            policy.max_p95_latency_increase_ratio,
            policy.min_p95_latency_increase_seconds,
        ),
        (
            "average_tokens",
            _average_tokens(baseline_summary),
            _average_tokens(candidate_summary),
            policy.max_average_tokens_increase_ratio,
            policy.min_average_tokens_increase,
        ),
        (
            "average_estimated_cost",
            baseline_summary.average_estimated_cost,
            candidate_summary.average_estimated_cost,
            policy.max_average_cost_increase_ratio,
            policy.min_average_cost_increase,
        ),
    )
    for metric, baseline_value, candidate_value, allowed_ratio, minimum_increase in lower_specs:
        result, finding = _lower_is_better(
            metric=metric,
            baseline=baseline_value,
            candidate=candidate_value,
            allowed_ratio=allowed_ratio,
            minimum_increase=minimum_increase,
        )
        metric_results.append(result)
        if finding:
            findings.append(finding)

    baseline_by_case = {item.case_id: item for item in baseline_report.results}
    candidate_by_case = {item.case_id: item for item in candidate.results}
    case_results: list[CaseRegressionResult] = []
    for case_id in sorted(baseline_by_case):
        baseline_case = baseline_by_case[case_id]
        candidate_case = candidate_by_case[case_id]
        reasons: list[str] = []
        if (
            policy.block_new_case_failure
            and baseline_case.passed
            and not candidate_case.passed
        ):
            reasons.append("passed_case_became_failed")
        if (
            baseline_case.status.value == "succeeded"
            and candidate_case.status.value != "succeeded"
        ):
            reasons.append("system_status_regression")
        if baseline_case.total_score - candidate_case.total_score > policy.max_case_score_drop:
            reasons.append("case_score_drop_exceeded")
        if (
            policy.block_tool_selection_regression
            and baseline_case.tool_selection_exact
            and not candidate_case.tool_selection_exact
        ):
            reasons.append("tool_selection_regression")
        case_result = CaseRegressionResult(
            case_id=case_id,
            baseline_status=baseline_case.status.value,
            candidate_status=candidate_case.status.value,
            baseline_passed=baseline_case.passed,
            candidate_passed=candidate_case.passed,
            baseline_score=baseline_case.total_score,
            candidate_score=candidate_case.total_score,
            score_delta=round(candidate_case.total_score - baseline_case.total_score, 4),
            baseline_tool_selection_exact=baseline_case.tool_selection_exact,
            candidate_tool_selection_exact=candidate_case.tool_selection_exact,
            passed=not reasons,
            reasons=reasons,
        )
        case_results.append(case_result)
        if reasons:
            findings.append(
                _finding(
                    "case_regression",
                    f"用例 {case_id} 回归失败：{', '.join(reasons)}。",
                    case_id=case_id,
                )
            )

    failed = any(
        item.severity == RegressionFindingSeverity.ERROR for item in findings
    )
    return RegressionGateReport(
        gate_id=gate_id or "gate-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        baseline_id=baseline.baseline_id,
        baseline_run_id=baseline_report.run_id,
        candidate_run_id=candidate.run_id,
        policy=policy,
        status=RegressionGateStatus.FAILED if failed else RegressionGateStatus.PASSED,
        comparable=True,
        passed=not failed,
        findings=findings,
        metric_results=metric_results,
        case_results=case_results,
        created_at=created_at or datetime.now(timezone.utc),
    )
