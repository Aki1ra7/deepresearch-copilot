"""M2-3 研究计划与 Claim 结构契约测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.evidence.models import ClaimStatus, ClaimType, EvidenceSourceType
from app.research.models import (
    ClaimCitationDraft,
    GeneratedClaimDraft,
    ResearchPlanDraft,
    ResearchSubQuestion,
)


def subquestion(question_id: str = "Q1") -> ResearchSubQuestion:
    return ResearchSubQuestion(
        question_id=question_id,
        question="机器人订单的时间范围是什么？",
        rationale="确认统计区间",
        source_types=[EvidenceSourceType.DATABASE],
        search_queries=["查询订单最早和最晚日期"],
        expected_evidence="订单日期最小值和最大值",
    )


def test_plan_rejects_duplicate_question_ids() -> None:
    with pytest.raises(ValidationError, match="question_id"):
        ResearchPlanDraft(
            objective="分析机器人订单数据",
            subquestions=[subquestion("Q1"), subquestion("Q1")],
            report_outline=["数据范围"],
        )


def test_plan_exposes_requested_source_types() -> None:
    plan = ResearchPlanDraft(
        objective="分析机器人订单数据",
        subquestions=[subquestion()],
        report_outline=["数据范围"],
    )

    assert plan.requested_source_types == {EvidenceSourceType.DATABASE}


def test_supported_claim_requires_supporting_citation() -> None:
    with pytest.raises(ValidationError, match="supports"):
        GeneratedClaimDraft(
            claim_type=ClaimType.INFERENCE,
            text="订单量呈增长趋势。",
            status=ClaimStatus.SUPPORTED,
            confidence_score=0.7,
            citations=[],
        )


def test_fact_without_support_must_be_insufficient() -> None:
    with pytest.raises(ValidationError, match="事实结论"):
        GeneratedClaimDraft(
            claim_type=ClaimType.FACT,
            text="订单总数为 720 条。",
            status=ClaimStatus.DRAFT,
            confidence_score=0.5,
            citations=[],
        )

    claim = GeneratedClaimDraft(
        claim_type=ClaimType.FACT,
        text="订单总数为 720 条。",
        status=ClaimStatus.SUPPORTED,
        confidence_score=0.9,
        citations=[
            ClaimCitationDraft(
                evidence_id="e9b965a6-0541-45a4-8d0c-ad8da40dfdcf"
            )
        ],
    )
    assert claim.status == ClaimStatus.SUPPORTED

