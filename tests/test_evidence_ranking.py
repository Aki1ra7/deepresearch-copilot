"""M2-4 evidence canonicalization, de-duplication, and ranking tests."""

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
from app.reporting.evidence_ranker import (
    normalize_source_url,
    rank_and_deduplicate_evidence,
)


NOW = datetime(2026, 8, 5, tzinfo=timezone.utc)


def evidence_record(evidence_id: str, **overrides) -> EvidenceRecord:
    values = {
        "evidence_id": evidence_id,
        "task_id": "task-1",
        "source_type": EvidenceSourceType.WEB,
        "data_origin": DataOrigin.PUBLIC,
        "title": "机器人市场报告",
        "excerpt": "机器人市场的销量和销售额保持增长。" * 12,
        "source_name": "Example Research",
        "source_url": "https://example.com/report",
        "source_locator": None,
        "source_query": None,
        "published_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "retrieved_at": NOW,
        "credibility_score": 0.8,
        "metadata": {"provider": "test"},
        "created_at": NOW,
    }
    values.update(overrides)
    return EvidenceRecord(**values)


def claim_record(claim_id: str, evidence_ids: list[str]) -> ClaimRecord:
    citations = [
        CitationRecord(
            claim_id=claim_id,
            evidence_id=evidence_id,
            task_id="task-1",
            relevance_score=0.9,
            created_at=NOW,
        )
        for evidence_id in evidence_ids
    ]
    return ClaimRecord(
        claim_id=claim_id,
        task_id="task-1",
        claim_type=ClaimType.FACT,
        text="机器人市场保持增长。",
        status=ClaimStatus.SUPPORTED,
        confidence_score=0.9,
        citations=citations,
        created_at=NOW,
        updated_at=NOW,
    )


def test_url_normalization_removes_tracking_and_sorts_query() -> None:
    normalized = normalize_source_url(
        "HTTPS://Example.COM:443//report/?utm_source=newsletter&b=2&a=1#part"
    )

    assert normalized == "https://example.com/report?a=1&b=2"


def test_duplicate_urls_share_one_stable_citation_number() -> None:
    tracked = evidence_record(
        "web-tracked",
        source_url="https://example.com/report?utm_source=search&a=1",
        credibility_score=0.6,
    )
    canonical = evidence_record(
        "web-canonical",
        source_url="https://example.com/report?a=1#summary",
        credibility_score=0.95,
    )
    claims = [
        claim_record("claim-a", [tracked.evidence_id]),
        claim_record("claim-b", [canonical.evidence_id]),
    ]

    ranking = rank_and_deduplicate_evidence(
        [tracked, canonical],
        claims,
        now=NOW,
    )

    assert len(ranking.items) == 1
    assert ranking.duplicate_count == 1
    assert ranking.items[0].evidence.evidence_id == "web-canonical"
    assert ranking.evidence_to_citation_number["web-tracked"] == 1
    assert ranking.evidence_to_citation_number["web-canonical"] == 1


def test_near_duplicate_web_content_is_merged() -> None:
    original = evidence_record("web-original")
    copied = evidence_record(
        "web-copy",
        source_url="https://mirror.example.org/robot-report",
        excerpt=original.excerpt + " ",
    )

    ranking = rank_and_deduplicate_evidence(
        [original, copied],
        [claim_record("claim-1", [original.evidence_id])],
        now=NOW,
    )

    assert len(ranking.items) == 1
    assert ranking.duplicate_count == 1


def test_database_duplicates_require_same_sql_and_result() -> None:
    first = evidence_record(
        "db-1",
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        source_url=None,
        source_locator="mysql://robotics_demo/orders",
        source_query="SELECT COUNT(*) AS total FROM robot_orders",
        excerpt='{"rows": [{"total": 720}]}',
    )
    duplicate = evidence_record(
        "db-2",
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        source_url=None,
        source_locator="mysql://robotics_demo/orders",
        source_query=" select  count(*) as total  from robot_orders ",
        excerpt='{"rows": [{"total": 720}]}',
    )
    changed_result = evidence_record(
        "db-3",
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        source_url=None,
        source_locator="mysql://robotics_demo/orders",
        source_query="SELECT COUNT(*) AS total FROM robot_orders",
        excerpt='{"rows": [{"total": 721}]}',
    )

    ranking = rank_and_deduplicate_evidence(
        [first, duplicate, changed_result],
        [claim_record("claim-db", [first.evidence_id])],
        now=NOW,
    )

    assert len(ranking.items) == 2
    assert ranking.duplicate_count == 1
