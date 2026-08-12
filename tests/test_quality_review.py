"""M3-3 规则审查、LLM Judge 与一次性补检索测试。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.evidence.models import EvidenceSourceType
from app.quality.judge import judge_error_verdict, judge_research_report
from app.quality.models import (
    QualityGrade,
    QualityIssue,
    QualityIssueCode,
    QualityMetrics,
    QualityReportRecord,
    QualitySeverity,
)
from app.quality.recovery import (
    RecoveryBudgetExceeded,
    RecoveryToolNotAllowed,
    enforce_recovery_tool_budget,
    recovery_tool_budget,
)
from app.quality.review import (
    build_supplemental_retrieval_prompt,
    decide_quality_review,
    evaluate_rule_review,
)
from app.quality.review_models import (
    JudgeDimensionResult,
    JudgeStatus,
    LLMJudgeVerdict,
    QualityReviewPolicy,
    ReviewDimensionName,
)
from app.reporting.citation_report import CitationReportValidation
from app.research.models import ResearchPlanDraft, ResearchSubQuestion


class FakeRunnable:
    def __init__(self, responses) -> None:
        self.responses = list(responses)

    async def ainvoke(self, messages):
        return self.responses.pop(0)


class FakeModel:
    def __init__(self, responses) -> None:
        self.responses = responses

    def with_structured_output(self, schema, **kwargs):
        assert kwargs == {"method": "json_mode", "include_raw": True}
        return FakeRunnable(self.responses)


def policy() -> QualityReviewPolicy:
    return QualityReviewPolicy()


def quality_report(
    *,
    score: float = 100,
    passed: bool = True,
    citation_coverage: float = 1,
    numeric_grounding_rate: float = 1,
    source_coverage: float = 1,
    origin_transparency: float = 1,
    issues: list[QualityIssue] | None = None,
) -> QualityReportRecord:
    return QualityReportRecord(
        report_id="11111111-1111-1111-1111-111111111111",
        task_id="22222222-2222-2222-2222-222222222222",
        report_version=1,
        created_at=datetime.now(timezone.utc),
        quality_score=score,
        grade=QualityGrade.A if score >= 90 else QualityGrade.C,
        passed=passed,
        metrics=QualityMetrics(
            citation_coverage=citation_coverage,
            numeric_grounding_rate=numeric_grounding_rate,
            source_coverage=source_coverage,
            average_evidence_credibility=1,
            origin_transparency=origin_transparency,
            eligible_claim_count=1,
            cited_claim_count=1 if citation_coverage == 1 else 0,
            numeric_token_count=1,
            supported_numeric_token_count=(
                1 if numeric_grounding_rate == 1 else 0
            ),
            requested_source_types=[EvidenceSourceType.DATABASE],
            captured_source_types=[EvidenceSourceType.DATABASE],
            missing_source_types=[],
        ),
        issues=issues or [],
        claim_assessments=[],
    )


def citation_validation(*, valid: bool = True) -> CitationReportValidation:
    return CitationReportValidation(
        valid=valid,
        citation_coverage=1,
        eligible_claim_count=1,
        cited_claim_count=1,
        citation_numbers=(1,),
        reference_numbers=(1,),
        errors=() if valid else ("引用编号不完整",),
    )


def judge_verdict(
    *,
    passed: bool,
    score: float,
    needs_recovery: bool = False,
) -> LLMJudgeVerdict:
    return LLMJudgeVerdict(
        status=JudgeStatus.COMPLETED,
        overall_score=score,
        passed=passed,
        needs_supplemental_retrieval=needs_recovery,
        recovery_query=("补充核心市场份额来源" if needs_recovery else None),
        dimensions=[
            JudgeDimensionResult(
                dimension=dimension,
                score=score,
                passed=passed,
                rationale="证据和报告已完成结构化审查。",
            )
            for dimension in ReviewDimensionName
        ],
        critical_issues=[] if passed else ["核心市场份额缺少来源"],
        summary="完成五维质量审查。",
    )


def research_plan() -> ResearchPlanDraft:
    return ResearchPlanDraft(
        objective="评估机器人市场",
        subquestions=[
            ResearchSubQuestion(
                question_id="Q1",
                question="市场规模是多少？",
                rationale="支持投入判断",
                source_types=[EvidenceSourceType.DATABASE],
                search_queries=["机器人市场规模"],
                expected_evidence="市场规模统计",
            )
        ],
        report_outline=["市场规模"],
        constraints=["区分仿真数据"],
    )


def test_rule_review_passes_complete_grounded_report() -> None:
    result = evaluate_rule_review(
        quality_report=quality_report(),
        citation_validation=citation_validation(),
        policy=policy(),
    )

    assert result.passed is True
    assert result.recovery_eligible is False
    assert result.findings == []


def test_missing_source_is_recoverable() -> None:
    issue = QualityIssue(
        code=QualityIssueCode.MISSING_PLANNED_SOURCE,
        severity=QualitySeverity.ERROR,
        message="缺少计划中的 web 来源。",
    )
    result = evaluate_rule_review(
        quality_report=quality_report(score=70, passed=False, issues=[issue]),
        citation_validation=citation_validation(),
        policy=policy(),
    )

    assert result.passed is False
    assert result.recovery_eligible is True
    assert result.hard_failure is False


def test_synthetic_misrepresentation_is_hard_failure() -> None:
    issue = QualityIssue(
        code=QualityIssueCode.SYNTHETIC_DATA_MISREPRESENTATION,
        severity=QualitySeverity.ERROR,
        message="仿真数据被表述为真实市场数据。",
    )
    rule_result = evaluate_rule_review(
        quality_report=quality_report(
            score=60,
            passed=False,
            origin_transparency=0,
            issues=[issue],
        ),
        citation_validation=citation_validation(),
        policy=policy(),
    )
    decision = decide_quality_review(
        rule_review=rule_result,
        judge_verdict=judge_verdict(
            passed=False,
            score=40,
            needs_recovery=True,
        ),
        policy=policy(),
        recovery_available=True,
    )

    assert rule_result.hard_failure is True
    assert decision.should_recover is False


def test_judge_can_trigger_only_one_recovery() -> None:
    rule_result = evaluate_rule_review(
        quality_report=quality_report(),
        citation_validation=citation_validation(),
        policy=policy(),
    )
    verdict = judge_verdict(passed=False, score=70, needs_recovery=True)

    first = decide_quality_review(
        rule_review=rule_result,
        judge_verdict=verdict,
        policy=policy(),
        recovery_available=True,
    )
    second = decide_quality_review(
        rule_review=rule_result,
        judge_verdict=verdict,
        policy=policy(),
        recovery_available=False,
    )

    assert first.should_recover is True
    assert second.should_recover is False
    assert "recovery_budget_exhausted" in second.reasons
    prompt = build_supplemental_retrieval_prompt(decision=first, policy=policy())
    assert "最多调用 6 次工具" in prompt
    assert "不得执行任何写入" in prompt


def test_judge_error_fails_closed_without_recovery() -> None:
    rule_result = evaluate_rule_review(
        quality_report=quality_report(),
        citation_validation=citation_validation(),
        policy=policy(),
    )
    verdict = judge_error_verdict(RuntimeError("模型超时"))
    decision = decide_quality_review(
        rule_review=rule_result,
        judge_verdict=verdict,
        policy=policy(),
        recovery_available=True,
    )

    assert verdict.status == JudgeStatus.ERROR
    assert decision.passed is False
    assert decision.should_recover is False


def test_recovery_budget_blocks_excess_and_write_tools() -> None:
    with recovery_tool_budget(2) as budget:
        enforce_recovery_tool_budget("网络搜索工具")
        enforce_recovery_tool_budget("文件内容读取工具")
        with pytest.raises(RecoveryBudgetExceeded):
            enforce_recovery_tool_budget("网络搜索工具")
        assert budget.used_tool_calls == 2

    with recovery_tool_budget(2):
        with pytest.raises(RecoveryToolNotAllowed):
            enforce_recovery_tool_budget("Markdown文档生成工具")

    enforce_recovery_tool_budget("Markdown文档生成工具")


@pytest.mark.asyncio
async def test_structured_judge_returns_valid_five_dimension_verdict() -> None:
    expected = judge_verdict(passed=True, score=92)
    actual = await judge_research_report(
        query="评估机器人市场",
        plan=research_plan(),
        evidence=[],
        claims=[],
        quality_report=quality_report(),
        citation_validation=citation_validation(),
        report_markdown="# 市场报告",
        policy=policy(),
        model=FakeModel([{"parsed": expected, "parsing_error": None}]),
    )

    assert actual == expected
    assert {item.dimension for item in actual.dimensions} == set(ReviewDimensionName)
