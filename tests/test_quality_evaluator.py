"""M2-5 deterministic grounding and uncertainty downgrade tests."""

from __future__ import annotations

from datetime import datetime, timezone

from app.evidence.models import (
    CitationRecord,
    ClaimRecord,
    ClaimStatus,
    ClaimType,
    DataOrigin,
    EvidenceRecord,
    EvidenceSourceType,
)
from app.quality import (
    QualityGrade,
    QualityIssueCode,
    build_claim_quality_updates,
    evaluate_research_quality,
    extract_numeric_tokens,
)
from app.research.models import ResearchPlanDraft, ResearchSubQuestion


NOW = datetime(2026, 8, 5, tzinfo=timezone.utc)


def research_plan(
    source_types: list[EvidenceSourceType] | None = None,
) -> ResearchPlanDraft:
    return ResearchPlanDraft(
        objective="核验机器人订单统计和数据边界",
        subquestions=[
            ResearchSubQuestion(
                question_id="Q1",
                question="订单总数与日期范围如何？",
                rationale="核验基础统计口径",
                source_types=source_types or [EvidenceSourceType.DATABASE],
                search_queries=["订单总数和日期范围"],
                expected_evidence="总数、最早和最晚日期",
            )
        ],
        report_outline=["核心事实"],
    )


def database_evidence() -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id="evidence-db",
        task_id="task-quality",
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        title="机器人订单核心统计",
        excerpt=(
            "total_orders=720, earliest=2024/1/1, latest=2026/6/29, "
            "weighted_margin=0.3028"
        ),
        source_name="MySQL:deepsearch_db",
        source_locator="deepsearch_db.robot_sales_orders",
        source_query=(
            "SELECT COUNT(*), MIN(order_date), MAX(order_date) "
            "FROM robot_sales_orders LIMIT 100"
        ),
        retrieved_at=NOW,
        credibility_score=0.9,
        metadata={"row_count": 1},
        created_at=NOW,
    )


def claim_record(
    claim_id: str,
    text: str,
    *,
    status: ClaimStatus = ClaimStatus.SUPPORTED,
    citations: bool = True,
    claim_type: ClaimType = ClaimType.FACT,
) -> ClaimRecord:
    citation_records = (
        [
            CitationRecord(
                claim_id=claim_id,
                evidence_id="evidence-db",
                task_id="task-quality",
                relevance_score=0.95,
                created_at=NOW,
            )
        ]
        if citations
        else []
    )
    return ClaimRecord(
        claim_id=claim_id,
        task_id="task-quality",
        claim_type=claim_type,
        text=text,
        status=status,
        confidence_score=0.9 if citations else 0,
        citations=citation_records,
        created_at=NOW,
        updated_at=NOW,
    )


def test_extract_numeric_tokens_handles_dates_units_and_excludes_identifiers() -> None:
    tokens = extract_numeric_tokens(
        "Q1 结论：2024-01-01 至 2026年6月29日，720条，"
        "加权毛利率 30.28%，收入 866.32万元。"
    )

    assert tokens == ["2024-01-01", "2026年6月29日", "720", "30.28%", "866.32万"]


def test_csv_columns_are_not_misread_as_thousands_separators() -> None:
    tokens = extract_numeric_tokens(
        "total_orders,earliest_order_date,latest_order_date\n"
        "720,2024-01-01,2026-06-29"
    )

    assert tokens == ["720", "2024-01-01", "2026-06-29"]


def test_fully_grounded_claims_receive_computable_a_grade() -> None:
    claims = [
        claim_record(
            "claim-fact",
            "仿真订单共 720 条，日期从 2024-01-01 至 2026-06-29。",
        ),
        claim_record(
            "claim-margin",
            "仿真样本加权毛利率为 30.28%。",
        ),
    ]

    result = evaluate_research_quality(
        plan=research_plan(),
        evidence=[database_evidence()],
        claims=claims,
    )

    assert result.passed is True
    assert result.grade == QualityGrade.A
    assert result.quality_score == 98.5
    assert result.metrics.citation_coverage == 1
    assert result.metrics.numeric_grounding_rate == 1
    assert result.metrics.source_coverage == 1
    assert result.issues == []
    assert build_claim_quality_updates(result) == []


def test_unsupported_number_is_flagged_and_claim_is_downgraded() -> None:
    unsupported = claim_record(
        "claim-unsupported",
        "建议未来 3 年投入 5,000 万元。",
        claim_type=ClaimType.RECOMMENDATION,
    )

    result = evaluate_research_quality(
        plan=research_plan(),
        evidence=[database_evidence()],
        claims=[unsupported],
    )

    assessment = result.claim_assessments[0]
    assert result.passed is False
    assert assessment.unsupported_numeric_tokens == ["3", "5,000万"]
    assert assessment.assessed_status == ClaimStatus.INSUFFICIENT_EVIDENCE
    assert assessment.assessed_confidence_score == 0.25
    assert assessment.downgrade_reasons == [
        QualityIssueCode.UNSUPPORTED_NUMERIC_CLAIM
    ]
    assert build_claim_quality_updates(result) == [
        ("claim-unsupported", ClaimStatus.INSUFFICIENT_EVIDENCE, 0.25)
    ]


def test_missing_source_is_reported_without_inventing_evidence() -> None:
    result = evaluate_research_quality(
        plan=research_plan(
            [EvidenceSourceType.DATABASE, EvidenceSourceType.WEB]
        ),
        evidence=[database_evidence()],
        claims=[claim_record("claim-fact", "仿真订单共 720 条。")],
    )

    assert result.metrics.source_coverage == 0.5
    assert result.metrics.missing_source_types == [EvidenceSourceType.WEB]
    assert any(
        issue.code == QualityIssueCode.MISSING_PLANNED_SOURCE
        for issue in result.issues
    )


def test_synthetic_boundary_negation_is_safe_but_false_reality_is_downgraded() -> None:
    safe = claim_record(
        "claim-safe",
        "该仿真结果不代表真实经营数据，样本数为 720 条。",
        claim_type=ClaimType.INFERENCE,
    )
    unsafe = claim_record(
        "claim-unsafe",
        "这是企业真实经营数据，订单为 720 条。",
    )
    safe_recommendation = claim_record(
        "claim-safe-recommendation",
        "仿真订单量仅用于演示，不得直接作为真实经营数据使用。",
        claim_type=ClaimType.RECOMMENDATION,
    )

    safe_result = evaluate_research_quality(
        plan=research_plan(),
        evidence=[database_evidence()],
        claims=[safe],
    )
    unsafe_result = evaluate_research_quality(
        plan=research_plan(),
        evidence=[database_evidence()],
        claims=[unsafe],
    )
    safe_recommendation_result = evaluate_research_quality(
        plan=research_plan(),
        evidence=[database_evidence()],
        claims=[safe_recommendation],
    )

    assert safe_result.passed is True
    assert safe_recommendation_result.passed is True
    assert not any(
        issue.code == QualityIssueCode.SYNTHETIC_DATA_MISREPRESENTATION
        for issue in safe_result.issues
    )
    assert unsafe_result.metrics.origin_transparency == 0
    assert unsafe_result.claim_assessments[0].assessed_status == (
        ClaimStatus.INSUFFICIENT_EVIDENCE
    )


def test_no_evidence_keeps_explicit_insufficient_claim_and_fails_quality_gate() -> None:
    gap_claim = claim_record(
        "claim-gap",
        "当前没有可验证证据。",
        status=ClaimStatus.INSUFFICIENT_EVIDENCE,
        citations=False,
        claim_type=ClaimType.INFERENCE,
    )

    result = evaluate_research_quality(
        plan=research_plan(),
        evidence=[],
        claims=[gap_claim],
    )

    assert result.passed is False
    assert result.grade == QualityGrade.D
    assert result.claim_assessments[0].assessed_status == (
        ClaimStatus.INSUFFICIENT_EVIDENCE
    )
    assert any(issue.code == QualityIssueCode.NO_EVIDENCE for issue in result.issues)
