"""Pydantic contracts for computable quality results."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evidence.models import ClaimStatus, EvidenceSourceType


class QualitySeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class QualityIssueCode(StrEnum):
    NO_EVIDENCE = "no_evidence"
    MISSING_PLANNED_SOURCE = "missing_planned_source"
    CLAIM_MISSING_CITATION = "claim_missing_citation"
    UNSUPPORTED_NUMERIC_CLAIM = "unsupported_numeric_claim"
    LOW_CREDIBILITY_EVIDENCE = "low_credibility_evidence"
    SYNTHETIC_DATA_MISREPRESENTATION = "synthetic_data_misrepresentation"


class QualityGrade(StrEnum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"


class QualityIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: QualityIssueCode
    severity: QualitySeverity
    message: str = Field(min_length=1, max_length=2_000)
    claim_id: str | None = Field(default=None, max_length=36)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    details: dict[str, str | int | float | bool | list[str]] = Field(
        default_factory=dict
    )


class ClaimQualityAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    claim_id: str = Field(min_length=1, max_length=36)
    original_status: ClaimStatus
    assessed_status: ClaimStatus
    original_confidence_score: float = Field(ge=0, le=1)
    assessed_confidence_score: float = Field(ge=0, le=1)
    citation_count: int = Field(ge=0)
    numeric_tokens: list[str] = Field(default_factory=list)
    supported_numeric_tokens: list[str] = Field(default_factory=list)
    unsupported_numeric_tokens: list[str] = Field(default_factory=list)
    downgrade_reasons: list[QualityIssueCode] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_numeric_partition(self) -> "ClaimQualityAssessment":
        all_tokens = set(self.numeric_tokens)
        classified = set(self.supported_numeric_tokens) | set(
            self.unsupported_numeric_tokens
        )
        if classified != all_tokens:
            raise ValueError("数字 token 必须全部归类为已支持或未支持")
        if set(self.supported_numeric_tokens) & set(self.unsupported_numeric_tokens):
            raise ValueError("同一数字 token 不能同时已支持与未支持")
        return self


class QualityMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation_coverage: float = Field(ge=0, le=1)
    numeric_grounding_rate: float = Field(ge=0, le=1)
    source_coverage: float = Field(ge=0, le=1)
    average_evidence_credibility: float = Field(ge=0, le=1)
    origin_transparency: float = Field(ge=0, le=1)
    eligible_claim_count: int = Field(ge=0)
    cited_claim_count: int = Field(ge=0)
    numeric_token_count: int = Field(ge=0)
    supported_numeric_token_count: int = Field(ge=0)
    requested_source_types: list[EvidenceSourceType] = Field(default_factory=list)
    captured_source_types: list[EvidenceSourceType] = Field(default_factory=list)
    missing_source_types: list[EvidenceSourceType] = Field(default_factory=list)


class QualityEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quality_score: float = Field(ge=0, le=100)
    grade: QualityGrade
    passed: bool
    metrics: QualityMetrics
    issues: list[QualityIssue] = Field(default_factory=list)
    claim_assessments: list[ClaimQualityAssessment] = Field(default_factory=list)


class QualityReportRecord(QualityEvaluation):
    report_id: str = Field(min_length=1, max_length=36)
    task_id: str = Field(min_length=1, max_length=36)
    report_version: int = Field(ge=1)
    created_at: datetime
