"""M3-3 规则审查、LLM Judge 与一次恢复循环的强类型契约。"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class JudgeStatus(StrEnum):
    COMPLETED = "completed"
    ERROR = "error"


class ReviewDimensionName(StrEnum):
    FACTUAL_GROUNDING = "factual_grounding"
    CITATION_INTEGRITY = "citation_integrity"
    SOURCE_APPROPRIATENESS = "source_appropriateness"
    BOUNDARY_COMPLIANCE = "boundary_compliance"
    REPORT_COMPLETENESS = "report_completeness"


class ReviewFindingSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class RecoveryStatus(StrEnum):
    NOT_NEEDED = "not_needed"
    COMPLETED = "completed"
    FAILED = "failed"


class QualityReviewPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_min_score: float = Field(default=80, ge=0, le=100)
    judge_min_score: float = Field(default=80, ge=0, le=100)
    min_citation_coverage: float = Field(default=0.9, ge=0, le=1)
    min_numeric_grounding_rate: float = Field(default=0.9, ge=0, le=1)
    min_source_coverage: float = Field(default=0.75, ge=0, le=1)
    max_recovery_attempts: int = Field(default=1, ge=0, le=1)
    max_recovery_tool_calls: int = Field(default=6, ge=1, le=20)


class RuleReviewFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(min_length=1, max_length=100)
    severity: ReviewFindingSeverity
    message: str = Field(min_length=1, max_length=2_000)
    recoverable: bool


class RuleReviewResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: float = Field(ge=0, le=100)
    passed: bool
    recovery_eligible: bool
    hard_failure: bool
    findings: list[RuleReviewFinding] = Field(default_factory=list)


class JudgeDimensionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dimension: ReviewDimensionName
    score: float = Field(ge=0, le=100)
    passed: bool
    rationale: str = Field(min_length=3, max_length=2_000)


class LLMJudgeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: JudgeStatus = JudgeStatus.COMPLETED
    overall_score: float = Field(ge=0, le=100)
    passed: bool
    needs_supplemental_retrieval: bool
    recovery_query: str | None = Field(default=None, max_length=2_000)
    dimensions: list[JudgeDimensionResult] = Field(default_factory=list, max_length=5)
    critical_issues: list[str] = Field(default_factory=list, max_length=12)
    summary: str = Field(min_length=3, max_length=3_000)
    error_message: str | None = Field(default=None, max_length=2_000)

    @model_validator(mode="after")
    def validate_verdict(self) -> "LLMJudgeVerdict":
        if self.status == JudgeStatus.ERROR:
            if self.passed or self.needs_supplemental_retrieval:
                raise ValueError("Judge 异常时不能通过或请求补检索")
            if not self.error_message:
                raise ValueError("Judge 异常时必须记录 error_message")
            return self

        dimensions = [item.dimension for item in self.dimensions]
        if set(dimensions) != set(ReviewDimensionName):
            raise ValueError("Judge 必须完整输出五个质量维度")
        if len(dimensions) != len(set(dimensions)):
            raise ValueError("Judge 质量维度不能重复")
        if self.passed and self.critical_issues:
            raise ValueError("存在 critical_issues 时 Judge 不能判定通过")
        if self.passed and self.needs_supplemental_retrieval:
            raise ValueError("Judge 通过时不能请求补检索")
        if self.needs_supplemental_retrieval and not self.recovery_query:
            raise ValueError("请求补检索时必须提供 recovery_query")
        return self


class QualityReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    should_recover: bool
    reasons: list[str] = Field(default_factory=list, max_length=20)
    recovery_query: str | None = Field(default=None, max_length=2_000)

    @model_validator(mode="after")
    def validate_decision(self) -> "QualityReviewDecision":
        if self.passed and self.should_recover:
            raise ValueError("审查通过后不能触发恢复")
        if self.should_recover and not self.recovery_query:
            raise ValueError("触发恢复时必须提供 recovery_query")
        return self


class QualityReviewCycle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cycle_index: int = Field(ge=0, le=1)
    quality_report_id: str = Field(min_length=1, max_length=36)
    quality_report_version: int = Field(ge=1)
    evidence_count: int = Field(ge=0)
    claim_count: int = Field(ge=0)
    rule_review: RuleReviewResult
    judge_verdict: LLMJudgeVerdict
    decision: QualityReviewDecision
    created_at: datetime


class RecoveryAttemptRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: RecoveryStatus
    attempted: bool
    prompt: str | None = Field(default=None, max_length=5_000)
    tool_call_count: int = Field(default=0, ge=0)
    evidence_count_before: int = Field(default=0, ge=0)
    evidence_count_after: int = Field(default=0, ge=0)
    new_evidence_count: int = Field(default=0, ge=0)
    error_message: str | None = Field(default=None, max_length=2_000)

    @model_validator(mode="after")
    def validate_attempt(self) -> "RecoveryAttemptRecord":
        if not self.attempted and self.status != RecoveryStatus.NOT_NEEDED:
            raise ValueError("未执行恢复时 status 必须是 not_needed")
        if self.attempted and not self.prompt:
            raise ValueError("执行恢复时必须记录 prompt")
        return self


class QualityReviewArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    task_id: str = Field(min_length=1, max_length=36)
    policy: QualityReviewPolicy
    cycles: list[QualityReviewCycle] = Field(min_length=1, max_length=2)
    recovery: RecoveryAttemptRecord
    final_passed: bool
    created_at: datetime

    @model_validator(mode="after")
    def validate_artifact(self) -> "QualityReviewArtifact":
        indexes = [cycle.cycle_index for cycle in self.cycles]
        if indexes != list(range(len(indexes))):
            raise ValueError("审查 cycle_index 必须从 0 连续递增")
        if self.final_passed != self.cycles[-1].decision.passed:
            raise ValueError("final_passed 必须等于最后一轮审查结果")
        if len(self.cycles) > 1 and not self.recovery.attempted:
            raise ValueError("存在第二轮审查时必须执行过恢复")
        return self
