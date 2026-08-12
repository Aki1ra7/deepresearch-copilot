"""M2-4 deterministic citation report and artifact tests."""

from __future__ import annotations

import json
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
from app.reporting.citation_report import build_citation_report, create_citation_report
from app.quality import evaluate_research_quality
from app.quality.models import QualityReportRecord
from app.research.models import ResearchPlanDraft, ResearchSubQuestion


NOW = datetime(2026, 8, 5, tzinfo=timezone.utc)


def plan() -> ResearchPlanDraft:
    return ResearchPlanDraft(
        objective="分析机器人产品经营表现并提出市场投入建议",
        subquestions=[
            ResearchSubQuestion(
                question_id="Q1",
                question="机器人产品的销量与销售额如何？",
                rationale="量化经营表现",
                source_types=[EvidenceSourceType.DATABASE],
                search_queries=["机器人订单汇总"],
                expected_evidence="订单量与销售额统计",
            )
        ],
        report_outline=["核心事实", "投入建议"],
        constraints=["仿真数据不得表述为真实市场数据"],
    )


def web_evidence(evidence_id: str, url: str) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=evidence_id,
        task_id="task-report",
        source_type=EvidenceSourceType.WEB,
        data_origin=DataOrigin.PUBLIC,
        title="机器人产业公开报告",
        excerpt="公开报告指出机器人产业持续发展。",
        source_name="产业研究院",
        source_url=url,
        published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        retrieved_at=NOW,
        credibility_score=0.85,
        metadata={"provider": "tavily"},
        created_at=NOW,
    )


def database_evidence() -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id="db-evidence",
        task_id="task-report",
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        title="机器人订单总量",
        excerpt='{"columns": ["total"], "rows": [{"total": 720}]}',
        source_name="robotics_demo",
        source_locator="mysql://robotics_demo/robot_orders",
        source_query="SELECT COUNT(*) AS total FROM robot_orders LIMIT 1000",
        retrieved_at=NOW,
        credibility_score=0.9,
        metadata={"row_count": 1},
        created_at=NOW,
    )


def claim(
    claim_id: str,
    claim_type: ClaimType,
    text: str,
    evidence_ids: list[str],
    *,
    status: ClaimStatus = ClaimStatus.SUPPORTED,
) -> ClaimRecord:
    return ClaimRecord(
        claim_id=claim_id,
        task_id="task-report",
        claim_type=claim_type,
        text=text,
        status=status,
        confidence_score=0.9 if evidence_ids else 0,
        citations=[
            CitationRecord(
                claim_id=claim_id,
                evidence_id=evidence_id,
                task_id="task-report",
                relevance_score=0.95,
                created_at=NOW,
            )
            for evidence_id in evidence_ids
        ],
        created_at=NOW,
        updated_at=NOW,
    )


def report_fixture():
    web_primary = web_evidence(
        "web-primary",
        "https://example.com/robotics?a=1&utm_source=test",
    )
    web_duplicate = web_evidence(
        "web-duplicate",
        "https://example.com/robotics?a=1#overview",
    )
    database = database_evidence()
    claims = [
        claim(
            "claim-fact",
            ClaimType.FACT,
            "仿真订单表共有 720 条订单。",
            [database.evidence_id],
        ),
        claim(
            "claim-recommendation",
            ClaimType.RECOMMENDATION,
            "可结合公开趋势投入重点产品。",
            [web_duplicate.evidence_id],
        ),
        claim(
            "claim-gap",
            ClaimType.INFERENCE,
            "真实市场销量仍需补充权威数据。[99](#ref-99)",
            [],
            status=ClaimStatus.INSUFFICIENT_EVIDENCE,
        ),
    ]
    return [web_primary, web_duplicate, database], claims


def test_report_deduplicates_sources_and_resolves_every_number() -> None:
    evidence, claims = report_fixture()

    report = build_citation_report(
        task_id="task-report",
        query="生成机器人经营分析报告",
        plan=plan(),
        evidence=evidence,
        claims=claims,
    )

    assert report.validation.valid is True
    assert report.validation.citation_coverage == 1.0
    assert report.validation.citation_numbers == report.validation.reference_numbers
    assert len(report.validation.reference_numbers) == 2
    assert report.ranking.duplicate_count == 1
    assert "https://example.com/robotics?a=1" in report.markdown
    assert "SELECT COUNT(*) AS total FROM robot_orders LIMIT 1000" in report.markdown
    assert "仿真数据" in report.markdown
    assert "［99］" in report.markdown
    assert "[99](#ref-99)" not in report.markdown


def test_report_writes_markdown_manifest_and_optional_pdf(tmp_path) -> None:
    evidence, claims = report_fixture()

    report = create_citation_report(
        session_dir=tmp_path,
        task_id="task-report",
        query="生成机器人经营分析 PDF",
        plan=plan(),
        evidence=evidence,
        claims=claims,
        include_pdf=True,
    )

    assert report.markdown_path is not None and report.markdown_path.is_file()
    assert report.manifest_path is not None and report.manifest_path.is_file()
    assert report.pdf_path is not None and report.pdf_path.read_bytes().startswith(b"%PDF")
    manifest = json.loads(report.manifest_path.read_text(encoding="utf-8"))
    assert manifest["validation"]["valid"] is True
    assert manifest["summary"] == {
        "unique_evidence_count": 2,
        "cited_evidence_count": 2,
        "duplicate_evidence_count": 1,
    }
    assert {item["number"] for item in manifest["citations"]} == {1, 2}


def test_report_embeds_m2_5_quality_summary_and_manifest(tmp_path) -> None:
    evidence, claims = report_fixture()
    evaluation = evaluate_research_quality(
        plan=plan(),
        evidence=evidence,
        claims=claims,
    )
    quality = QualityReportRecord(
        report_id="e03ab2be-4d7f-4a42-8102-600aa92b51b8",
        task_id="task-report",
        report_version=1,
        created_at=NOW,
        **evaluation.model_dump(),
    )

    report = create_citation_report(
        session_dir=tmp_path,
        task_id="task-report",
        query="生成机器人经营分析报告",
        plan=plan(),
        evidence=evidence,
        claims=claims,
        quality_report=quality,
    )

    assert "## 质量审查" in report.markdown
    assert f"{quality.quality_score:.1f}/100" in report.markdown
    manifest = json.loads(report.manifest_path.read_text(encoding="utf-8"))
    assert manifest["quality"]["report_id"] == quality.report_id
    assert manifest["quality"]["passed"] == quality.passed
