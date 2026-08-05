"""M2-3 结构化研究计划与 Claim 生成模型。"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evidence.models import (
    CitationRelationship,
    ClaimStatus,
    ClaimType,
    EvidenceSourceType,
)


class ResearchSubQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question_id: str = Field(min_length=1, max_length=32)
    question: str = Field(min_length=3, max_length=1_000)
    rationale: str = Field(min_length=3, max_length=1_000)
    source_types: list[EvidenceSourceType] = Field(min_length=1, max_length=4)
    search_queries: list[str] = Field(min_length=1, max_length=8)
    expected_evidence: str = Field(min_length=3, max_length=1_000)

    @model_validator(mode="after")
    def ensure_unique_values(self) -> "ResearchSubQuestion":
        if len(self.source_types) != len(set(self.source_types)):
            raise ValueError("source_types 不能重复")
        normalized_queries = [item.casefold() for item in self.search_queries]
        if len(normalized_queries) != len(set(normalized_queries)):
            raise ValueError("search_queries 不能重复")
        return self


class ResearchPlanDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    objective: str = Field(min_length=5, max_length=2_000)
    subquestions: list[ResearchSubQuestion] = Field(min_length=1, max_length=8)
    report_outline: list[str] = Field(min_length=1, max_length=12)
    constraints: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def ensure_unique_plan_items(self) -> "ResearchPlanDraft":
        ids = [item.question_id.casefold() for item in self.subquestions]
        if len(ids) != len(set(ids)):
            raise ValueError("研究子问题 question_id 不能重复")
        questions = [item.question.casefold() for item in self.subquestions]
        if len(questions) != len(set(questions)):
            raise ValueError("研究子问题不能重复")
        outline = [item.casefold() for item in self.report_outline]
        if len(outline) != len(set(outline)):
            raise ValueError("报告大纲不能重复")
        return self

    @property
    def requested_source_types(self) -> frozenset[EvidenceSourceType]:
        return frozenset(
            source_type
            for subquestion in self.subquestions
            for source_type in subquestion.source_types
        )


class ResearchPlanRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str
    task_id: str
    plan_version: int
    plan: ResearchPlanDraft
    generation_attempts: int
    created_at: datetime


class ClaimCitationDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    evidence_id: str = Field(min_length=1, max_length=36)
    relationship: CitationRelationship = CitationRelationship.SUPPORTS
    relevance_score: float = Field(default=1.0, ge=0, le=1)
    notes: str | None = Field(default=None, max_length=2_000)


class GeneratedClaimDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    claim_type: ClaimType
    text: str = Field(min_length=3, max_length=10_000)
    status: ClaimStatus
    confidence_score: float = Field(ge=0, le=1)
    reasoning: str | None = Field(default=None, max_length=10_000)
    citations: list[ClaimCitationDraft] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_citation_contract(self) -> "GeneratedClaimDraft":
        evidence_ids = [item.evidence_id for item in self.citations]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("同一结论不能重复引用同一证据")
        has_support = any(
            item.relationship == CitationRelationship.SUPPORTS
            for item in self.citations
        )
        if self.status == ClaimStatus.SUPPORTED and not has_support:
            raise ValueError("supported 结论至少需要一条 supports 证据")
        if self.claim_type == ClaimType.FACT and not has_support:
            if self.status != ClaimStatus.INSUFFICIENT_EVIDENCE:
                raise ValueError("事实结论缺少支持证据时必须标记 insufficient_evidence")
        return self


class GeneratedClaimBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[GeneratedClaimDraft] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def ensure_unique_claims(self) -> "GeneratedClaimBatch":
        texts = [item.text.casefold() for item in self.claims]
        if len(texts) != len(set(texts)):
            raise ValueError("结论文本不能重复")
        return self


class GeneratedResearchPlan(BaseModel):
    plan: ResearchPlanDraft
    attempts: int = Field(ge=1, le=3)


class GeneratedClaims(BaseModel):
    batch: GeneratedClaimBatch
    attempts: int = Field(ge=0, le=3)


def new_plan_id() -> str:
    return str(uuid.uuid4())

