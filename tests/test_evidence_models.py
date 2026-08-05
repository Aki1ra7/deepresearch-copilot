"""M2-1 证据与结论 Pydantic 契约测试。"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.evidence import (
    ClaimCreate,
    ClaimStatus,
    ClaimType,
    DataOrigin,
    EvidenceCreate,
    EvidenceSourceType,
)


def task_id() -> str:
    return str(uuid.uuid4())


def test_web_evidence_requires_url_and_builds_stable_hash() -> None:
    payload = {
        "task_id": task_id(),
        "source_type": EvidenceSourceType.WEB,
        "data_origin": DataOrigin.PUBLIC,
        "title": "机器人产业政策",
        "excerpt": "政策提出推动机器人产业高质量发展。",
        "source_url": "https://example.com/robot-policy",
        "credibility_score": 0.8,
    }

    first = EvidenceCreate(**payload)
    second = EvidenceCreate(**payload)

    assert first.content_hash == second.content_hash
    assert len(first.content_hash or "") == 64


def test_web_evidence_without_url_is_rejected() -> None:
    with pytest.raises(ValidationError, match="source_url"):
        EvidenceCreate(
            task_id=task_id(),
            source_type=EvidenceSourceType.WEB,
            data_origin=DataOrigin.PUBLIC,
            title="缺少链接",
            excerpt="该网页证据无法回溯。",
        )


def test_database_evidence_records_sql_and_synthetic_origin() -> None:
    evidence = EvidenceCreate(
        task_id=task_id(),
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        title="机器人产品收入",
        excerpt="样本订单收入合计为 682,227,320 元。",
        source_locator="deepsearch_db.robot_sales_orders",
        source_query="SELECT SUM(revenue) FROM robot_sales_orders",
        metadata={"unit": "CNY", "row_count": 720},
    )

    assert evidence.data_origin == DataOrigin.SYNTHETIC
    assert evidence.metadata["row_count"] == 720


def test_database_evidence_without_sql_is_rejected() -> None:
    with pytest.raises(ValidationError, match="source_query"):
        EvidenceCreate(
            task_id=task_id(),
            source_type=EvidenceSourceType.DATABASE,
            data_origin=DataOrigin.INTERNAL,
            title="数据库结论",
            excerpt="缺少实际查询口径。",
        )


def test_claim_explicitly_distinguishes_fact_inference_and_recommendation() -> None:
    values = {
        ClaimCreate(
            task_id=task_id(),
            claim_type=claim_type,
            text=f"{claim_type.value} 示例",
            status=ClaimStatus.DRAFT,
        ).claim_type
        for claim_type in ClaimType
    }

    assert values == {
        ClaimType.FACT,
        ClaimType.INFERENCE,
        ClaimType.RECOMMENDATION,
    }


def test_confidence_score_must_be_between_zero_and_one() -> None:
    with pytest.raises(ValidationError):
        ClaimCreate(
            task_id=task_id(),
            claim_type=ClaimType.FACT,
            text="非法置信度",
            confidence_score=1.1,
        )

