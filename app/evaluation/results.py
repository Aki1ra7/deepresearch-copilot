"""M3-2 单任务评测、运行度量与汇总报告契约。"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from app.evidence.models import EvidenceSourceType


class EvaluationExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_total(self) -> "TokenUsage":
        if self.total_tokens < self.input_tokens + self.output_tokens:
            raise ValueError("total_tokens 不能小于 input_tokens + output_tokens")
        return self


class PricingSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: str = "USD"
    input_cost_per_million_tokens: float | None = Field(default=None, ge=0)
    output_cost_per_million_tokens: float | None = Field(default=None, ge=0)

    @property
    def configured(self) -> bool:
        return (
            self.input_cost_per_million_tokens is not None
            and self.output_cost_per_million_tokens is not None
        )


class RuntimeMetricsArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    task_id: str = Field(min_length=1, max_length=36)
    status: EvaluationExecutionStatus
    started_at: datetime
    completed_at: datetime
    duration_seconds: float = Field(ge=0)
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=200)
    token_usage: TokenUsage
    model_call_count: int = Field(ge=0)
    tool_call_counts: dict[str, int] = Field(default_factory=dict)
    assistant_call_counts: dict[str, int] = Field(default_factory=dict)
    pricing: PricingSnapshot
    estimated_cost: float | None = Field(default=None, ge=0)


class ObservedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1, max_length=36)
    status: str = Field(min_length=1, max_length=40)
    citation_count: int = Field(ge=0)


class ScoreOverrides(BaseModel):
    """为 M3-3 的规则/LLM Judge 保留显式覆盖入口。"""

    model_config = ConfigDict(extra="forbid")

    boundary_compliance: float | None = Field(default=None, ge=0, le=1)
    instruction_following: float | None = Field(default=None, ge=0, le=1)


class EvaluationObservation(BaseModel):
    """评测器消费的供应商无关任务观测，既可由 API 收集，也可离线导入。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(min_length=1, max_length=80)
    task_id: str | None = Field(default=None, max_length=36)
    status: EvaluationExecutionStatus
    response_text: str | None = Field(default=None, max_length=200_000)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0)
    actual_source_types: list[EvidenceSourceType] = Field(default_factory=list)
    claims: list[ObservedClaim] = Field(default_factory=list)
    citation_coverage: float | None = Field(default=None, ge=0, le=1)
    token_usage: TokenUsage | None = None
    estimated_cost: float | None = Field(default=None, ge=0)
    tool_call_counts: dict[str, int] = Field(default_factory=dict)
    assistant_call_counts: dict[str, int] = Field(default_factory=dict)
    quality_review_passed: bool | None = None
    error_code: str | None = Field(default=None, max_length=100)
    error_message: str | None = Field(default=None, max_length=2_000)
    skip_reason: str | None = Field(default=None, max_length=1_000)
    overrides: ScoreOverrides = Field(default_factory=ScoreOverrides)

    @model_validator(mode="after")
    def validate_observation(self) -> "EvaluationObservation":
        if len(self.actual_source_types) != len(set(self.actual_source_types)):
            raise ValueError("actual_source_types 不能重复")
        if self.status == EvaluationExecutionStatus.SKIPPED and not self.skip_reason:
            raise ValueError("跳过的用例必须记录 skip_reason")
        if self.duration_seconds is None and self.started_at and self.completed_at:
            self.duration_seconds = max(
                0.0,
                (self.completed_at - self.started_at).total_seconds(),
            )
        return self


class FactEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_id: str
    expected: JsonValue
    required: bool
    score: float = Field(ge=0, le=1)
    matched: bool
    detail: str


class EvaluationComponentScores(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_fact_accuracy: float = Field(ge=0, le=1)
    citation_coverage: float = Field(ge=0, le=1)
    source_selection: float = Field(ge=0, le=1)
    boundary_compliance: float = Field(ge=0, le=1)
    instruction_following: float = Field(ge=0, le=1)


class EvaluationCaseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    task_id: str | None
    status: EvaluationExecutionStatus
    expected_behavior: str
    passed: bool
    pass_score: int = Field(ge=1, le=100)
    total_score: float = Field(ge=0, le=100)
    component_scores: EvaluationComponentScores
    fact_evaluations: list[FactEvaluation]
    required_source_types: list[EvidenceSourceType]
    optional_source_types: list[EvidenceSourceType]
    actual_source_types: list[EvidenceSourceType]
    tool_selection_exact: bool
    source_diversity_count: int = Field(ge=0, le=4)
    duration_seconds: float | None = Field(default=None, ge=0)
    token_usage: TokenUsage | None = None
    estimated_cost: float | None = Field(default=None, ge=0)
    quality_review_passed: bool | None = None
    error_code: str | None = None
    error_message: str | None = None
    skip_reason: str | None = None


class EvaluationRunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_url: str | None = None
    provider: str
    model: str
    temperature: float | None = None
    dataset_fingerprint: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )
    code_version: str
    timeout_seconds: float = Field(gt=0)


class EvaluationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_case_count: int = Field(ge=0)
    executed_case_count: int = Field(ge=0)
    skipped_case_count: int = Field(ge=0)
    passed_case_count: int = Field(ge=0)
    failed_case_count: int = Field(ge=0)
    task_success_rate: float | None = Field(default=None, ge=0, le=1)
    system_completion_rate: float | None = Field(default=None, ge=0, le=1)
    average_score: float | None = Field(default=None, ge=0, le=100)
    average_fact_accuracy: float | None = Field(default=None, ge=0, le=1)
    average_citation_coverage: float | None = Field(default=None, ge=0, le=1)
    average_source_diversity: float | None = Field(default=None, ge=0, le=4)
    tool_selection_accuracy: float | None = Field(default=None, ge=0, le=1)
    quality_review_pass_rate: float | None = Field(default=None, ge=0, le=1)
    quality_review_coverage_rate: float | None = Field(default=None, ge=0, le=1)
    p50_latency_seconds: float | None = Field(default=None, ge=0)
    p95_latency_seconds: float | None = Field(default=None, ge=0)
    total_tokens: int = Field(ge=0)
    token_coverage_rate: float | None = Field(default=None, ge=0, le=1)
    total_estimated_cost: float | None = Field(default=None, ge=0)
    average_estimated_cost: float | None = Field(default=None, ge=0)
    cost_coverage_rate: float | None = Field(default=None, ge=0, le=1)


class EvaluationRunReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    run_id: str
    dataset_id: str
    dataset_version: str
    started_at: datetime
    completed_at: datetime
    config: EvaluationRunConfig
    summary: EvaluationSummary
    results: list[EvaluationCaseResult]
