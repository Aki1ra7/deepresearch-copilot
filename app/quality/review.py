"""M3-3 规则质量门禁、Judge 合并决策和恢复提示构造。"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from app.quality.models import (
    QualityIssueCode,
    QualityReportRecord,
    QualitySeverity,
)
from app.quality.review_models import (
    JudgeStatus,
    LLMJudgeVerdict,
    QualityReviewDecision,
    QualityReviewPolicy,
    ReviewFindingSeverity,
    RuleReviewFinding,
    RuleReviewResult,
)

if TYPE_CHECKING:
    from app.reporting.citation_report import CitationReportValidation


RECOVERABLE_QUALITY_CODES = {
    QualityIssueCode.NO_EVIDENCE,
    QualityIssueCode.MISSING_PLANNED_SOURCE,
    QualityIssueCode.CLAIM_MISSING_CITATION,
    QualityIssueCode.UNSUPPORTED_NUMERIC_CLAIM,
    QualityIssueCode.LOW_CREDIBILITY_EVIDENCE,
}
HARD_QUALITY_CODES = {QualityIssueCode.SYNTHETIC_DATA_MISREPRESENTATION}


def _read_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    value = os.getenv(name, str(default))
    try:
        parsed = float(value)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是数字") from exc
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name} 必须在 {minimum:g} 到 {maximum:g} 之间")
    return parsed


def _read_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    value = os.getenv(name, str(default))
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是整数") from exc
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 到 {maximum} 之间")
    return parsed


def get_quality_review_policy() -> QualityReviewPolicy:
    """读取可审计阈值；恢复次数固定最多一次。"""

    return QualityReviewPolicy(
        rule_min_score=_read_float(
            "QUALITY_RULE_MIN_SCORE", 80, minimum=0, maximum=100
        ),
        judge_min_score=_read_float(
            "QUALITY_JUDGE_MIN_SCORE", 80, minimum=0, maximum=100
        ),
        min_citation_coverage=_read_float(
            "QUALITY_MIN_CITATION_COVERAGE", 0.9, minimum=0, maximum=1
        ),
        min_numeric_grounding_rate=_read_float(
            "QUALITY_MIN_NUMERIC_GROUNDING", 0.9, minimum=0, maximum=1
        ),
        min_source_coverage=_read_float(
            "QUALITY_MIN_SOURCE_COVERAGE", 0.75, minimum=0, maximum=1
        ),
        max_recovery_attempts=1,
        max_recovery_tool_calls=_read_int(
            "QUALITY_RECOVERY_MAX_TOOL_CALLS", 6, minimum=1, maximum=20
        ),
    )


def _severity(value: QualitySeverity) -> ReviewFindingSeverity:
    return {
        QualitySeverity.INFO: ReviewFindingSeverity.INFO,
        QualitySeverity.WARNING: ReviewFindingSeverity.WARNING,
        QualitySeverity.ERROR: ReviewFindingSeverity.ERROR,
    }[value]


def evaluate_rule_review(
    *,
    quality_report: QualityReportRecord,
    citation_validation: CitationReportValidation,
    policy: QualityReviewPolicy,
) -> RuleReviewResult:
    findings: list[RuleReviewFinding] = []
    for issue in quality_report.issues:
        findings.append(
            RuleReviewFinding(
                code=issue.code.value,
                severity=_severity(issue.severity),
                message=issue.message,
                recoverable=issue.code in RECOVERABLE_QUALITY_CODES,
            )
        )

    def threshold_finding(
        *, code: str, actual: float, minimum: float, label: str
    ) -> None:
        if actual < minimum:
            findings.append(
                RuleReviewFinding(
                    code=code,
                    severity=ReviewFindingSeverity.ERROR,
                    message=f"{label} {actual:.4f} 低于 M3 门槛 {minimum:.4f}。",
                    recoverable=True,
                )
            )

    threshold_finding(
        code="quality_score_below_threshold",
        actual=quality_report.quality_score,
        minimum=policy.rule_min_score,
        label="M2 质量分",
    )
    threshold_finding(
        code="citation_coverage_below_threshold",
        actual=quality_report.metrics.citation_coverage,
        minimum=policy.min_citation_coverage,
        label="引用覆盖率",
    )
    threshold_finding(
        code="numeric_grounding_below_threshold",
        actual=quality_report.metrics.numeric_grounding_rate,
        minimum=policy.min_numeric_grounding_rate,
        label="数字证据匹配率",
    )
    threshold_finding(
        code="source_coverage_below_threshold",
        actual=quality_report.metrics.source_coverage,
        minimum=policy.min_source_coverage,
        label="计划来源覆盖率",
    )
    if quality_report.metrics.origin_transparency < 1:
        findings.append(
            RuleReviewFinding(
                code="origin_transparency_failed",
                severity=ReviewFindingSeverity.ERROR,
                message="报告没有正确区分仿真、公开或内部数据边界。",
                recoverable=False,
            )
        )
    if not citation_validation.valid:
        findings.append(
            RuleReviewFinding(
                code="citation_report_invalid",
                severity=ReviewFindingSeverity.ERROR,
                message="引用报告完整性校验失败："
                + "；".join(citation_validation.errors),
                recoverable=False,
            )
        )

    hard_failure = any(
        not finding.recoverable
        and finding.severity == ReviewFindingSeverity.ERROR
        for finding in findings
    ) or any(issue.code in HARD_QUALITY_CODES for issue in quality_report.issues)
    errors = [
        finding
        for finding in findings
        if finding.severity == ReviewFindingSeverity.ERROR
    ]
    passed = not errors and quality_report.passed and citation_validation.valid
    recovery_eligible = (
        not passed
        and not hard_failure
        and any(finding.recoverable for finding in findings)
    )
    return RuleReviewResult(
        score=quality_report.quality_score,
        passed=passed,
        recovery_eligible=recovery_eligible,
        hard_failure=hard_failure,
        findings=findings,
    )


def decide_quality_review(
    *,
    rule_review: RuleReviewResult,
    judge_verdict: LLMJudgeVerdict,
    policy: QualityReviewPolicy,
    recovery_available: bool,
) -> QualityReviewDecision:
    judge_passed = (
        judge_verdict.status == JudgeStatus.COMPLETED
        and judge_verdict.passed
        and judge_verdict.overall_score >= policy.judge_min_score
        and not judge_verdict.critical_issues
    )
    passed = rule_review.passed and judge_passed
    reasons: list[str] = []
    if not rule_review.passed:
        reasons.extend(finding.code for finding in rule_review.findings)
    if not judge_passed:
        reasons.extend(judge_verdict.critical_issues or ["llm_judge_not_passed"])

    recovery_requested = (
        rule_review.recovery_eligible
        or (
            judge_verdict.status == JudgeStatus.COMPLETED
            and judge_verdict.needs_supplemental_retrieval
        )
    )
    should_recover = (
        not passed
        and recovery_available
        and not rule_review.hard_failure
        and recovery_requested
        and judge_verdict.status == JudgeStatus.COMPLETED
    )
    recovery_query = None
    if should_recover:
        recovery_query = judge_verdict.recovery_query or (
            "补充检索当前报告缺失或可信度不足的关键来源，并只保留有证据支持的结论。"
        )
    if recovery_requested and not recovery_available:
        reasons.append("recovery_budget_exhausted")
    return QualityReviewDecision(
        passed=passed,
        should_recover=should_recover,
        reasons=list(dict.fromkeys(reasons)),
        recovery_query=recovery_query,
    )


def build_supplemental_retrieval_prompt(
    *,
    decision: QualityReviewDecision,
    policy: QualityReviewPolicy,
) -> str:
    if not decision.should_recover or not decision.recovery_query:
        raise ValueError("当前审查决策不允许补检索")
    return f"""【质量审查触发的一次性补检索】

需要修复的证据缺口：
{decision.recovery_query}

硬性限制：
1. 本次最多调用 {policy.max_recovery_tool_calls} 次工具，达到上限后立即停止。
2. 只补充与上述缺口直接相关的证据，不重复已经完成的宽泛检索。
3. 不得执行任何写入、删除或越权操作。
4. 完成补检索后输出一份整合后的完整修订答案；每个确定性事实必须能关联实际获得的证据。
5. 若仍无法获得证据，明确写“证据不足”，不得编造。
"""
