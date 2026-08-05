"""结构化计划和 Claim 的重试、来源边界与 ID 白名单测试。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.evidence.models import (
    ClaimStatus,
    ClaimType,
    DataOrigin,
    EvidenceRecord,
    EvidenceSourceType,
)
from app.research.models import (
    ClaimCitationDraft,
    GeneratedClaimBatch,
    GeneratedClaimDraft,
    ResearchPlanDraft,
    ResearchSubQuestion,
)
from app.research.planning import generate_research_plan
from app.research.structured import StructuredGenerationError
from app.research.synthesis import build_claim_writes, generate_claims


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


def plan(source_type: EvidenceSourceType) -> ResearchPlanDraft:
    return ResearchPlanDraft(
        objective="验证机器人订单统计范围",
        subquestions=[
            ResearchSubQuestion(
                question_id="Q1",
                question="订单覆盖什么日期范围？",
                rationale="避免混淆年度口径",
                source_types=[source_type],
                search_queries=["订单最早和最晚日期"],
                expected_evidence="最早日期和最晚日期",
            )
        ],
        report_outline=["统计口径"],
        constraints=["仿真数据声明"],
    )


@pytest.mark.asyncio
async def test_plan_retries_when_model_uses_unavailable_source() -> None:
    generated = await generate_research_plan(
        query="分析订单日期",
        available_sources=frozenset({EvidenceSourceType.DATABASE}),
        model=FakeModel(
            [
                {"parsed": plan(EvidenceSourceType.WEB), "parsing_error": None},
                {"parsed": plan(EvidenceSourceType.DATABASE), "parsing_error": None},
            ]
        ),
    )

    assert generated.attempts == 2
    assert generated.plan.requested_source_types == {EvidenceSourceType.DATABASE}


@pytest.mark.asyncio
async def test_structured_generation_fails_after_two_invalid_outputs() -> None:
    with pytest.raises(StructuredGenerationError):
        await generate_research_plan(
            query="分析订单日期",
            available_sources=frozenset({EvidenceSourceType.DATABASE}),
            model=FakeModel(
                [
                    {"parsed": None, "parsing_error": ValueError("bad json")},
                    {"parsed": None, "parsing_error": ValueError("bad json")},
                ]
            ),
        )


def evidence() -> EvidenceRecord:
    timestamp = datetime.now(timezone.utc)
    return EvidenceRecord(
        evidence_id="5b0c6c7a-1361-4497-96f5-633a993ab4e2",
        task_id="4c4f89cb-2706-47d0-954b-56381c1b3f51",
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        title="订单统计",
        excerpt="order_count\n720",
        source_query="SELECT COUNT(*) FROM robot_sales_orders LIMIT 100",
        created_at=timestamp,
    )


def claim_batch(evidence_id: str) -> GeneratedClaimBatch:
    return GeneratedClaimBatch(
        claims=[
            GeneratedClaimDraft(
                claim_type=ClaimType.FACT,
                text="仿真订单总数为 720 条。",
                status=ClaimStatus.SUPPORTED,
                confidence_score=0.95,
                citations=[ClaimCitationDraft(evidence_id=evidence_id)],
            )
        ]
    )


@pytest.mark.asyncio
async def test_claim_generation_retries_unknown_evidence_id() -> None:
    item = evidence()
    generated = await generate_claims(
        query="订单有多少条？",
        final_result="仿真订单共 720 条。",
        evidence=[item],
        model=FakeModel(
            [
                {
                    "parsed": claim_batch("e9b965a6-0541-45a4-8d0c-ad8da40dfdcf"),
                    "parsing_error": None,
                },
                {"parsed": claim_batch(item.evidence_id), "parsing_error": None},
            ]
        ),
    )
    writes = build_claim_writes(item.task_id, generated)

    assert generated.attempts == 2
    assert writes[0].citations[0].evidence_id == item.evidence_id
    assert writes[0].claim.task_id == item.task_id


@pytest.mark.asyncio
async def test_no_evidence_creates_explicit_gap_claim_without_llm() -> None:
    generated = await generate_claims(
        query="分析市场",
        final_result="没有可用信息",
        evidence=[],
        model=object(),
    )

    assert generated.attempts == 0
    assert generated.batch.claims[0].status == ClaimStatus.INSUFFICIENT_EVIDENCE
    assert generated.batch.claims[0].citations == []

