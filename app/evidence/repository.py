"""MySQL 证据仓储：保存 Evidence、Claim 及其可审计引用关系。"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator, Sequence

from mysql.connector import Error, connect
from mysql.connector.abstracts import MySQLConnectionAbstract

from app.evidence.models import (
    CitationCreate,
    CitationRecord,
    CitationRelationship,
    ClaimCreate,
    ClaimRecord,
    ClaimStatus,
    ClaimType,
    ClaimWrite,
    DataOrigin,
    EvidenceCreate,
    EvidenceRecord,
    EvidenceSourceType,
)
from app.storage import get_db_config


CREATE_EVIDENCE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS research_evidence (
    evidence_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    source_type VARCHAR(24) NOT NULL,
    data_origin VARCHAR(24) NOT NULL,
    title VARCHAR(500) NOT NULL,
    excerpt TEXT NOT NULL,
    source_name VARCHAR(255) NULL,
    source_url VARCHAR(2048) NULL,
    source_locator VARCHAR(700) NULL,
    source_query TEXT NULL,
    published_at DATETIME(6) NULL,
    retrieved_at DATETIME(6) NOT NULL,
    credibility_score DECIMAL(4,3) NOT NULL DEFAULT 0.500,
    metadata_json JSON NOT NULL,
    content_hash CHAR(64) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_research_evidence_id_task (evidence_id, task_id),
    INDEX idx_research_evidence_task_retrieved (task_id, retrieved_at DESC),
    INDEX idx_research_evidence_task_source (task_id, source_type),
    INDEX idx_research_evidence_task_hash (task_id, content_hash),
    CONSTRAINT fk_research_evidence_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_research_evidence_source CHECK (
        source_type IN ('web', 'database', 'knowledge_base', 'uploaded_file')
    ),
    CONSTRAINT chk_research_evidence_origin CHECK (
        data_origin IN ('public', 'internal', 'user_provided', 'synthetic')
    ),
    CONSTRAINT chk_research_evidence_score CHECK (
        credibility_score >= 0 AND credibility_score <= 1
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_CLAIMS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS research_claims (
    claim_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    claim_type VARCHAR(24) NOT NULL,
    claim_text TEXT NOT NULL,
    claim_status VARCHAR(32) NOT NULL DEFAULT 'draft',
    confidence_score DECIMAL(4,3) NOT NULL DEFAULT 0.500,
    reasoning TEXT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_research_claim_id_task (claim_id, task_id),
    INDEX idx_research_claim_task_created (task_id, created_at),
    INDEX idx_research_claim_task_type (task_id, claim_type),
    CONSTRAINT fk_research_claim_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_research_claim_type CHECK (
        claim_type IN ('fact', 'inference', 'recommendation')
    ),
    CONSTRAINT chk_research_claim_status CHECK (
        claim_status IN ('draft', 'supported', 'disputed', 'insufficient_evidence')
    ),
    CONSTRAINT chk_research_claim_score CHECK (
        confidence_score >= 0 AND confidence_score <= 1
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_CITATIONS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS claim_evidence_links (
    claim_id CHAR(36) NOT NULL,
    evidence_id CHAR(36) NOT NULL,
    task_id CHAR(36) NOT NULL,
    relationship VARCHAR(16) NOT NULL DEFAULT 'supports',
    relevance_score DECIMAL(4,3) NOT NULL DEFAULT 1.000,
    notes TEXT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (claim_id, evidence_id),
    INDEX idx_claim_evidence_evidence (evidence_id, claim_id),
    INDEX idx_claim_evidence_task (task_id),
    CONSTRAINT fk_claim_evidence_claim
        FOREIGN KEY (claim_id, task_id)
        REFERENCES research_claims(claim_id, task_id)
        ON DELETE CASCADE,
    CONSTRAINT fk_claim_evidence_evidence
        FOREIGN KEY (evidence_id, task_id)
        REFERENCES research_evidence(evidence_id, task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_claim_evidence_relationship CHECK (
        relationship IN ('supports', 'contradicts', 'context')
    ),
    CONSTRAINT chk_claim_evidence_score CHECK (
        relevance_score >= 0 AND relevance_score <= 1
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


class EvidenceRepositoryError(RuntimeError):
    """证据持久化不可用或写入失败。"""


class EvidenceNotFoundError(EvidenceRepositoryError):
    """证据不存在，或不属于指定任务。"""


class ClaimNotFoundError(EvidenceRepositoryError):
    """指定结论不存在。"""


def _db_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _metadata(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        loaded = json.loads(value)
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _as_evidence(row: dict) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=row["evidence_id"],
        task_id=row["task_id"],
        source_type=EvidenceSourceType(row["source_type"]),
        data_origin=DataOrigin(row["data_origin"]),
        title=row["title"],
        excerpt=row["excerpt"],
        source_name=row["source_name"],
        source_url=row["source_url"],
        source_locator=row["source_locator"],
        source_query=row["source_query"],
        published_at=row["published_at"],
        retrieved_at=row["retrieved_at"],
        credibility_score=float(row["credibility_score"]),
        metadata=_metadata(row["metadata_json"]),
        content_hash=row["content_hash"],
        created_at=row["created_at"],
    )


def _as_citation(row: dict) -> CitationRecord:
    return CitationRecord(
        claim_id=row["claim_id"],
        evidence_id=row["evidence_id"],
        task_id=row["task_id"],
        relationship=CitationRelationship(row["relationship"]),
        relevance_score=float(row["relevance_score"]),
        notes=row["notes"],
        created_at=row["created_at"],
    )


def _as_claim(row: dict, citations: list[CitationRecord]) -> ClaimRecord:
    return ClaimRecord(
        claim_id=row["claim_id"],
        task_id=row["task_id"],
        claim_type=ClaimType(row["claim_type"]),
        text=row["claim_text"],
        status=ClaimStatus(row["claim_status"]),
        confidence_score=float(row["confidence_score"]),
        reasoning=row["reasoning"],
        citations=citations,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class MySQLEvidenceRepository:
    def __init__(self, connection_timeout_seconds: int = 3) -> None:
        self.connection_timeout_seconds = connection_timeout_seconds

    def _config(self) -> dict[str, object]:
        config = get_db_config().copy()
        config["autocommit"] = False
        config["connection_timeout"] = self.connection_timeout_seconds
        return config

    @contextmanager
    def _connection(self) -> Iterator[MySQLConnectionAbstract]:
        try:
            with connect(**self._config()) as connection:
                try:
                    yield connection
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
        except Error as error:
            raise EvidenceRepositoryError(
                f"证据数据库操作失败：{getattr(error, 'msg', str(error))}"
            ) from error

    def initialize(self) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(CREATE_EVIDENCE_TABLE_SQL)
                cursor.execute(CREATE_CLAIMS_TABLE_SQL)
                cursor.execute(CREATE_CITATIONS_TABLE_SQL)

    @staticmethod
    def _ensure_task(cursor: object, task_id: str) -> None:
        cursor.execute(
            "SELECT 1 FROM research_tasks WHERE task_id = %s",
            (task_id,),
        )
        if cursor.fetchone() is None:
            raise EvidenceRepositoryError(f"研究任务不存在：{task_id}")

    def create_evidence(self, evidence: EvidenceCreate) -> EvidenceRecord:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                self._ensure_task(cursor, evidence.task_id)
                cursor.execute(
                    """
                    INSERT INTO research_evidence (
                        evidence_id, task_id, source_type, data_origin, title,
                        excerpt, source_name, source_url, source_locator,
                        source_query, published_at, retrieved_at,
                        credibility_score, metadata_json, content_hash
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        evidence.evidence_id,
                        evidence.task_id,
                        evidence.source_type.value,
                        evidence.data_origin.value,
                        evidence.title,
                        evidence.excerpt,
                        evidence.source_name,
                        str(evidence.source_url) if evidence.source_url else None,
                        evidence.source_locator,
                        evidence.source_query,
                        _db_datetime(evidence.published_at),
                        _db_datetime(evidence.retrieved_at),
                        evidence.credibility_score,
                        json.dumps(evidence.metadata, ensure_ascii=False),
                        evidence.content_hash,
                    ),
                )
        record = self.get_evidence(evidence.evidence_id)
        if record is None:
            raise EvidenceRepositoryError("证据创建后无法读取。")
        return record

    def get_evidence(self, evidence_id: str) -> EvidenceRecord | None:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    "SELECT * FROM research_evidence WHERE evidence_id = %s",
                    (evidence_id,),
                )
                row = cursor.fetchone()
        return _as_evidence(row) if row else None

    def list_evidence(
        self,
        task_id: str,
        *,
        source_type: EvidenceSourceType | None = None,
        limit: int = 100,
    ) -> list[EvidenceRecord]:
        safe_limit = min(max(limit, 1), 200)
        query = "SELECT * FROM research_evidence WHERE task_id = %s"
        params: list[object] = [task_id]
        if source_type is not None:
            query += " AND source_type = %s"
            params.append(source_type.value)
        query += " ORDER BY retrieved_at, created_at, evidence_id LIMIT %s"
        params.append(safe_limit)
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(query, tuple(params))
                rows = cursor.fetchall()
        return [_as_evidence(row) for row in rows]

    def create_claim(
        self,
        claim: ClaimCreate,
        citations: Sequence[CitationCreate],
    ) -> ClaimRecord:
        if claim.status == ClaimStatus.SUPPORTED and not any(
            item.relationship == CitationRelationship.SUPPORTS for item in citations
        ):
            raise EvidenceRepositoryError(
                "supported 结论必须至少关联一条 supports 证据。"
            )

        evidence_ids = [item.evidence_id for item in citations]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise EvidenceRepositoryError("同一结论不能重复关联同一条证据。")

        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                self._ensure_task(cursor, claim.task_id)
                if evidence_ids:
                    placeholders = ", ".join(["%s"] * len(evidence_ids))
                    cursor.execute(
                        f"""
                        SELECT evidence_id FROM research_evidence
                        WHERE task_id = %s AND evidence_id IN ({placeholders})
                        """,
                        (claim.task_id, *evidence_ids),
                    )
                    found = {row["evidence_id"] for row in cursor.fetchall()}
                    missing = sorted(set(evidence_ids) - found)
                    if missing:
                        raise EvidenceNotFoundError(
                            "证据不存在或不属于当前任务：" + ", ".join(missing)
                        )

                cursor.execute(
                    """
                    INSERT INTO research_claims (
                        claim_id, task_id, claim_type, claim_text,
                        claim_status, confidence_score, reasoning
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        claim.claim_id,
                        claim.task_id,
                        claim.claim_type.value,
                        claim.text,
                        claim.status.value,
                        claim.confidence_score,
                        claim.reasoning,
                    ),
                )
                if citations:
                    cursor.executemany(
                        """
                        INSERT INTO claim_evidence_links (
                            claim_id, evidence_id, task_id, relationship,
                            relevance_score, notes
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                claim.claim_id,
                                item.evidence_id,
                                claim.task_id,
                                item.relationship.value,
                                item.relevance_score,
                                item.notes,
                            )
                            for item in citations
                        ],
                    )
        record = self.get_claim(claim.claim_id)
        if record is None:
            raise EvidenceRepositoryError("结论创建后无法读取。")
        return record

    def replace_claims(
        self,
        task_id: str,
        writes: Sequence[ClaimWrite],
    ) -> list[ClaimRecord]:
        """在一个事务中校验并替换任务 Claim，避免只写入半批结果。"""

        if not writes:
            raise EvidenceRepositoryError("Claim 批次不能为空。")
        if any(item.claim.task_id != task_id for item in writes):
            raise EvidenceRepositoryError("Claim 批次包含其他任务的数据。")

        claim_ids = [item.claim.claim_id for item in writes]
        if len(claim_ids) != len(set(claim_ids)):
            raise EvidenceRepositoryError("Claim 批次包含重复 claim_id。")
        evidence_ids = sorted(
            {
                citation.evidence_id
                for item in writes
                for citation in item.citations
            }
        )

        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                self._ensure_task(cursor, task_id)
                if evidence_ids:
                    placeholders = ", ".join(["%s"] * len(evidence_ids))
                    cursor.execute(
                        f"""
                        SELECT evidence_id FROM research_evidence
                        WHERE task_id = %s AND evidence_id IN ({placeholders})
                        """,
                        (task_id, *evidence_ids),
                    )
                    found = {row["evidence_id"] for row in cursor.fetchall()}
                    missing = sorted(set(evidence_ids) - found)
                    if missing:
                        raise EvidenceNotFoundError(
                            "证据不存在或不属于当前任务：" + ", ".join(missing)
                        )

                cursor.execute(
                    "DELETE FROM research_claims WHERE task_id = %s",
                    (task_id,),
                )
                cursor.executemany(
                    """
                    INSERT INTO research_claims (
                        claim_id, task_id, claim_type, claim_text,
                        claim_status, confidence_score, reasoning
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            item.claim.claim_id,
                            task_id,
                            item.claim.claim_type.value,
                            item.claim.text,
                            item.claim.status.value,
                            item.claim.confidence_score,
                            item.claim.reasoning,
                        )
                        for item in writes
                    ],
                )
                citation_rows = [
                    (
                        item.claim.claim_id,
                        citation.evidence_id,
                        task_id,
                        citation.relationship.value,
                        citation.relevance_score,
                        citation.notes,
                    )
                    for item in writes
                    for citation in item.citations
                ]
                if citation_rows:
                    cursor.executemany(
                        """
                        INSERT INTO claim_evidence_links (
                            claim_id, evidence_id, task_id, relationship,
                            relevance_score, notes
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        citation_rows,
                    )
        return self.list_claims(task_id, limit=max(len(writes), 1))

    def _citations_for_claims(
        self,
        cursor: object,
        claim_ids: list[str],
    ) -> dict[str, list[CitationRecord]]:
        result = {claim_id: [] for claim_id in claim_ids}
        if not claim_ids:
            return result
        placeholders = ", ".join(["%s"] * len(claim_ids))
        cursor.execute(
            f"""
            SELECT * FROM claim_evidence_links
            WHERE claim_id IN ({placeholders})
            ORDER BY claim_id, created_at, evidence_id
            """,
            tuple(claim_ids),
        )
        for row in cursor.fetchall():
            result[row["claim_id"]].append(_as_citation(row))
        return result

    def get_claim(self, claim_id: str) -> ClaimRecord | None:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    "SELECT * FROM research_claims WHERE claim_id = %s",
                    (claim_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    return None
                citation_map = self._citations_for_claims(cursor, [claim_id])
        return _as_claim(row, citation_map[claim_id])

    def list_claims(
        self,
        task_id: str,
        *,
        claim_type: ClaimType | None = None,
        limit: int = 100,
    ) -> list[ClaimRecord]:
        safe_limit = min(max(limit, 1), 200)
        query = "SELECT * FROM research_claims WHERE task_id = %s"
        params: list[object] = [task_id]
        if claim_type is not None:
            query += " AND claim_type = %s"
            params.append(claim_type.value)
        query += " ORDER BY created_at, claim_id LIMIT %s"
        params.append(safe_limit)
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(query, tuple(params))
                rows = cursor.fetchall()
                ids = [row["claim_id"] for row in rows]
                citation_map = self._citations_for_claims(cursor, ids)
        return [_as_claim(row, citation_map[row["claim_id"]]) for row in rows]

    def apply_claim_quality_updates(
        self,
        task_id: str,
        updates: Sequence[tuple[str, ClaimStatus, float]],
    ) -> list[ClaimRecord]:
        """原子应用 M2-5 审查产生的 Claim 状态与置信度降级。"""

        if not updates:
            return self.list_claims(task_id, limit=200)
        claim_ids = [claim_id for claim_id, _status, _score in updates]
        if len(claim_ids) != len(set(claim_ids)):
            raise EvidenceRepositoryError("Claim 质量更新包含重复 claim_id。")
        if any(score < 0 or score > 1 for _claim_id, _status, score in updates):
            raise EvidenceRepositoryError("Claim 质量更新的置信度必须位于 0 到 1。")

        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                self._ensure_task(cursor, task_id)
                placeholders = ", ".join(["%s"] * len(claim_ids))
                cursor.execute(
                    f"""
                    SELECT claim_id FROM research_claims
                    WHERE task_id = %s AND claim_id IN ({placeholders})
                    """,
                    (task_id, *claim_ids),
                )
                found = {row["claim_id"] for row in cursor.fetchall()}
                missing = sorted(set(claim_ids) - found)
                if missing:
                    raise ClaimNotFoundError(
                        "Claim 不存在或不属于当前任务：" + ", ".join(missing)
                    )
                cursor.executemany(
                    """
                    UPDATE research_claims
                    SET claim_status = %s,
                        confidence_score = %s,
                        updated_at = UTC_TIMESTAMP(6)
                    WHERE task_id = %s AND claim_id = %s
                    """,
                    [
                        (status.value, score, task_id, claim_id)
                        for claim_id, status, score in updates
                    ],
                )
        return self.list_claims(task_id, limit=200)
