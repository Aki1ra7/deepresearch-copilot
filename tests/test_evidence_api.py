"""任务证据与结论只读 API 测试。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.api import server
from app.observability import InMemoryPerformanceRepository, InMemoryTraceRepository
from app.evidence import (
    CitationRecord,
    CitationRelationship,
    ClaimRecord,
    ClaimStatus,
    ClaimType,
    DataOrigin,
    EvidenceRecord,
    EvidenceSourceType,
)


def now() -> datetime:
    return datetime.now(timezone.utc)


class StubTaskRepository:
    def __init__(self, existing_task_id: str) -> None:
        self.existing_task_id = existing_task_id

    def initialize(self) -> int:
        return 0

    def get_task(self, task_id: str):
        return object() if task_id == self.existing_task_id else None


class StubEvidenceRepository:
    def __init__(self, evidence: EvidenceRecord, claim: ClaimRecord) -> None:
        self.evidence = evidence
        self.claim = claim

    def initialize(self) -> None:
        return None

    def list_evidence(self, task_id, *, source_type=None, limit=100):
        if source_type and self.evidence.source_type != source_type:
            return []
        return [self.evidence][:limit]

    def list_claims(self, task_id, *, claim_type=None, limit=100):
        if claim_type and self.claim.claim_type != claim_type:
            return []
        return [self.claim][:limit]


class StubResearchRepository:
    def initialize(self) -> None:
        return None


class StubQualityRepository:
    def initialize(self) -> None:
        return None


def test_evidence_and_claims_can_be_queried_by_task(monkeypatch) -> None:
    task_id = str(uuid.uuid4())
    evidence_id = str(uuid.uuid4())
    claim_id = str(uuid.uuid4())
    timestamp = now()
    evidence = EvidenceRecord(
        evidence_id=evidence_id,
        task_id=task_id,
        source_type=EvidenceSourceType.DATABASE,
        data_origin=DataOrigin.SYNTHETIC,
        title="机器人订单收入",
        excerpt="收入合计为 682,227,320 元。",
        source_query="SELECT SUM(revenue) FROM robot_sales_orders",
        credibility_score=0.9,
        created_at=timestamp,
    )
    citation = CitationRecord(
        claim_id=claim_id,
        evidence_id=evidence_id,
        task_id=task_id,
        relationship=CitationRelationship.SUPPORTS,
        relevance_score=1,
        created_at=timestamp,
    )
    claim = ClaimRecord(
        claim_id=claim_id,
        task_id=task_id,
        claim_type=ClaimType.FACT,
        text="样本订单收入合计为 682,227,320 元。",
        status=ClaimStatus.SUPPORTED,
        confidence_score=0.9,
        citations=[citation],
        created_at=timestamp,
        updated_at=timestamp,
    )
    monkeypatch.setattr(server, "task_repository", StubTaskRepository(task_id))
    monkeypatch.setattr(
        server,
        "evidence_repository",
        StubEvidenceRepository(evidence, claim),
    )
    monkeypatch.setattr(server, "research_repository", StubResearchRepository())
    monkeypatch.setattr(server, "quality_repository", StubQualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )

    with TestClient(server.app) as client:
        evidence_response = client.get(
            f"/api/tasks/{task_id}/evidence",
            params={"source_type": "database"},
        )
        claims_response = client.get(
            f"/api/tasks/{task_id}/claims",
            params={"claim_type": "fact"},
        )

    assert evidence_response.status_code == 200
    assert evidence_response.json()["evidence"][0]["data_origin"] == "synthetic"
    assert claims_response.status_code == 200
    payload = claims_response.json()["claims"][0]
    assert payload["claim_type"] == "fact"
    assert payload["citations"][0]["evidence_id"] == evidence_id


def test_evidence_api_returns_404_for_unknown_task(monkeypatch) -> None:
    task_id = str(uuid.uuid4())
    monkeypatch.setattr(server, "task_repository", StubTaskRepository(task_id))

    class EmptyEvidenceRepository:
        def initialize(self):
            return None

        def list_evidence(self, task_id, *, source_type=None, limit=100):
            return []

    monkeypatch.setattr(server, "evidence_repository", EmptyEvidenceRepository())
    monkeypatch.setattr(server, "research_repository", StubResearchRepository())
    monkeypatch.setattr(server, "quality_repository", StubQualityRepository())
    monkeypatch.setattr(server, "trace_repository", InMemoryTraceRepository())
    monkeypatch.setattr(
        server,
        "performance_repository",
        InMemoryPerformanceRepository(),
    )
    with TestClient(server.app) as client:
        response = client.get(f"/api/tasks/{uuid.uuid4()}/evidence")

    assert response.status_code == 404
