"""M3-4 版本化基线、回归阈值和门禁结果契约。"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evaluation.results import EvaluationRunReport


class RegressionBaselineScope(StrEnum):
    SMOKE = "smoke"
    FULL = "full"


class RegressionGateStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCOMPARABLE = "incomparable"


class RegressionFindingSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class MetricDirection(StrEnum):
    HIGHER_IS_BETTER = "higher_is_better"
    LOWER_IS_BETTER = "lower_is_better"


class RegressionGatePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: str = "1.0.0"
    policy_id: str = Field(min_length=1, max_length=100)
    min_total_case_count: int = Field(default=30, ge=1, le=10_000)
    min_executed_case_count: int = Field(default=27, ge=1, le=10_000)
    max_skipped_case_count: int = Field(default=3, ge=0, le=10_000)
    min_quality_review_coverage: float = Field(default=1.0, ge=0, le=1)
    min_token_coverage: float = Field(default=0.9, ge=0, le=1)
    require_exact_case_set: bool = True
    require_same_dataset: bool = True
    require_dataset_fingerprint: bool = True
    require_same_model: bool = True
    require_same_temperature: bool = True
    block_new_case_failure: bool = True
    block_tool_selection_regression: bool = True
    max_task_success_rate_drop: float = Field(default=0.02, ge=0, le=1)
    max_system_completion_rate_drop: float = Field(default=0.02, ge=0, le=1)
    max_average_score_drop: float = Field(default=3.0, ge=0, le=100)
    max_fact_accuracy_drop: float = Field(default=0.03, ge=0, le=1)
    max_citation_coverage_drop: float = Field(default=0.03, ge=0, le=1)
    max_tool_selection_accuracy_drop: float = Field(default=0.05, ge=0, le=1)
    max_quality_review_pass_rate_drop: float = Field(default=0.02, ge=0, le=1)
    max_case_score_drop: float = Field(default=5.0, ge=0, le=100)
    max_p95_latency_increase_ratio: float = Field(default=0.3, ge=0, le=10)
    min_p95_latency_increase_seconds: float = Field(default=5.0, ge=0)
    max_average_tokens_increase_ratio: float = Field(default=0.3, ge=0, le=10)
    min_average_tokens_increase: float = Field(default=1_000, ge=0)
    max_average_cost_increase_ratio: float = Field(default=0.25, ge=0, le=10)
    min_average_cost_increase: float = Field(default=0.000001, ge=0)

    @model_validator(mode="after")
    def validate_case_counts(self) -> "RegressionGatePolicy":
        if self.min_executed_case_count > self.min_total_case_count:
            raise ValueError("min_executed_case_count 不能大于 min_total_case_count")
        return self


class RegressionBaselineArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: str = "1.0.0"
    baseline_id: str = Field(min_length=1, max_length=120)
    scope: RegressionBaselineScope
    source_report_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: datetime
    notes: str | None = Field(default=None, max_length=4_000)
    report: EvaluationRunReport


class RegressionFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(min_length=1, max_length=120)
    severity: RegressionFindingSeverity
    message: str = Field(min_length=1, max_length=2_000)
    metric: str | None = Field(default=None, max_length=120)
    case_id: str | None = Field(default=None, max_length=80)


class MetricRegressionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str
    direction: MetricDirection
    baseline_value: float | None
    candidate_value: float | None
    absolute_delta: float | None
    relative_change: float | None
    allowed_change: float
    evaluated: bool
    passed: bool


class CaseRegressionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    baseline_status: str
    candidate_status: str
    baseline_passed: bool
    candidate_passed: bool
    baseline_score: float
    candidate_score: float
    score_delta: float
    baseline_tool_selection_exact: bool
    candidate_tool_selection_exact: bool
    passed: bool
    reasons: list[str] = Field(default_factory=list)


class RegressionGateReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0.0"
    gate_id: str = Field(min_length=1, max_length=120)
    baseline_id: str = Field(min_length=1, max_length=120)
    baseline_run_id: str
    candidate_run_id: str
    policy: RegressionGatePolicy
    status: RegressionGateStatus
    comparable: bool
    passed: bool
    findings: list[RegressionFinding] = Field(default_factory=list)
    metric_results: list[MetricRegressionResult] = Field(default_factory=list)
    case_results: list[CaseRegressionResult] = Field(default_factory=list)
    created_at: datetime

    @model_validator(mode="after")
    def validate_status(self) -> "RegressionGateReport":
        if self.passed != (self.status == RegressionGateStatus.PASSED):
            raise ValueError("passed 必须与 status=passed 保持一致")
        if self.comparable == (self.status == RegressionGateStatus.INCOMPARABLE):
            raise ValueError("comparable 必须与 incomparable 状态相反")
        return self
