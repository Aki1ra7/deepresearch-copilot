"""M2 证据、结论与引用的领域模型。"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from enum import StrEnum
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)


def utc_now() -> datetime:
    """返回带 UTC 时区的当前时间，方便 API 与数据库统一时间语义。"""

    return datetime.now(timezone.utc)


class EvidenceSourceType(StrEnum):
    WEB = "web"
    DATABASE = "database"
    KNOWLEDGE_BASE = "knowledge_base"
    UPLOADED_FILE = "uploaded_file"


class DataOrigin(StrEnum):
    """区分公开、内部、用户上传和仿真数据，防止混淆数据性质。"""

    PUBLIC = "public"
    INTERNAL = "internal"
    USER_PROVIDED = "user_provided"
    SYNTHETIC = "synthetic"


class ClaimType(StrEnum):
    FACT = "fact"
    INFERENCE = "inference"
    RECOMMENDATION = "recommendation"


class ClaimStatus(StrEnum):
    DRAFT = "draft"
    SUPPORTED = "supported"
    DISPUTED = "disputed"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class CitationRelationship(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    CONTEXT = "context"


class EvidenceCreate(BaseModel):
    """写入证据库的最小证据单元。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    evidence_id: str = Field(default_factory=lambda: str(uuid.uuid4()), max_length=36)
    task_id: str = Field(min_length=1, max_length=36)
    source_type: EvidenceSourceType
    data_origin: DataOrigin
    title: str = Field(min_length=1, max_length=500)
    excerpt: str = Field(min_length=1, max_length=10_000)
    source_name: str | None = Field(default=None, max_length=255)
    source_url: AnyHttpUrl | None = None
    source_locator: str | None = Field(default=None, max_length=700)
    source_query: str | None = Field(default=None, max_length=20_000)
    published_at: datetime | None = None
    retrieved_at: datetime = Field(default_factory=utc_now)
    credibility_score: float = Field(default=0.5, ge=0, le=1)
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    content_hash: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )

    @model_validator(mode="after")
    def validate_source_locator(self) -> "EvidenceCreate":
        if self.source_type == EvidenceSourceType.WEB and self.source_url is None:
            raise ValueError("网页证据必须提供 source_url")
        if self.source_type == EvidenceSourceType.DATABASE and not self.source_query:
            raise ValueError("数据库证据必须记录 source_query（实际 SQL）")
        if self.source_type in {
            EvidenceSourceType.KNOWLEDGE_BASE,
            EvidenceSourceType.UPLOADED_FILE,
        } and not self.source_locator:
            raise ValueError("知识库或上传文件证据必须提供 source_locator")

        if self.content_hash is None:
            canonical = json.dumps(
                {
                    "source_type": self.source_type.value,
                    "title": self.title,
                    "excerpt": self.excerpt,
                    "source_url": str(self.source_url) if self.source_url else None,
                    "source_locator": self.source_locator,
                    "source_query": self.source_query,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            self.content_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return self


class EvidenceRecord(EvidenceCreate):
    created_at: datetime


class CitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    evidence_id: str = Field(min_length=1, max_length=36)
    relationship: CitationRelationship = CitationRelationship.SUPPORTS
    relevance_score: float = Field(default=1.0, ge=0, le=1)
    notes: str | None = Field(default=None, max_length=2_000)


class CitationRecord(CitationCreate):
    claim_id: str
    task_id: str
    created_at: datetime


class ClaimCreate(BaseModel):
    """事实、推断或建议；证据关系通过 Citation 单独持久化。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    claim_id: str = Field(default_factory=lambda: str(uuid.uuid4()), max_length=36)
    task_id: str = Field(min_length=1, max_length=36)
    claim_type: ClaimType
    text: str = Field(min_length=1, max_length=10_000)
    status: ClaimStatus = ClaimStatus.DRAFT
    confidence_score: float = Field(default=0.5, ge=0, le=1)
    reasoning: str | None = Field(default=None, max_length=10_000)


class ClaimRecord(ClaimCreate):
    citations: list[CitationRecord] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ClaimWrite(BaseModel):
    """一次原子写入中的结论及其证据关系。"""

    model_config = ConfigDict(extra="forbid")

    claim: ClaimCreate
    citations: list[CitationCreate] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_write_contract(self) -> "ClaimWrite":
        evidence_ids = [item.evidence_id for item in self.citations]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("同一结论不能重复关联同一证据")
        if self.claim.status == ClaimStatus.SUPPORTED and not any(
            item.relationship == CitationRelationship.SUPPORTS
            for item in self.citations
        ):
            raise ValueError("supported 结论必须至少关联一条 supports 证据")
        return self
