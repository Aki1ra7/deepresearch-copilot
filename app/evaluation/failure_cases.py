"""M3-5 真实幻觉、误判与运行失败案例契约和可追溯校验。"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evaluation.dataset import PROJECT_ROOT


DEFAULT_FAILURE_CASE_DATASET = (
    PROJECT_ROOT
    / "data"
    / "robotics_demo"
    / "evaluation"
    / "failure_cases_v1.json"
)


class FailureCategory(StrEnum):
    HALLUCINATION = "hallucination"
    CALCULATION_ERROR = "calculation_error"
    SCOPE_ERROR = "scope_error"
    EVALUATOR_FALSE_POSITIVE = "evaluator_false_positive"
    INSTRUCTION_MISREAD = "instruction_misread"
    RUNTIME_COMPATIBILITY = "runtime_compatibility"
    EXTERNAL_DEPENDENCY = "external_dependency"
    AGENT_LOOP = "agent_loop"


class FailureSeverity(StrEnum):
    BLOCKER = "blocker"
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"


class FailureResolutionStatus(StrEnum):
    FIXED = "fixed"
    MITIGATED = "mitigated"
    OPEN = "open"


class FailureSourceKind(StrEnum):
    LOCAL_FILE = "local_file"
    TASK_ID = "task_id"
    ERROR_MESSAGE = "error_message"
    USER_OBSERVATION = "user_observation"


class FailureSourceReference(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: FailureSourceKind
    value: str = Field(min_length=1, max_length=1_000)
    description: str = Field(min_length=1, max_length=1_000)


class FailureCase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(pattern=r"^M3-F-[0-9]{3}$")
    title: str = Field(min_length=3, max_length=200)
    occurred_on: date
    category: FailureCategory
    severity: FailureSeverity
    status: FailureResolutionStatus
    real_observation: bool = True
    contains_sensitive_data: bool = False
    source_references: list[FailureSourceReference] = Field(min_length=1)
    symptom: str = Field(min_length=10, max_length=4_000)
    expected_behavior: str = Field(min_length=10, max_length=4_000)
    actual_behavior: str = Field(min_length=10, max_length=4_000)
    root_cause: str = Field(min_length=10, max_length=4_000)
    impact: str = Field(min_length=10, max_length=4_000)
    detection: str = Field(min_length=10, max_length=4_000)
    resolution: str | None = Field(default=None, max_length=4_000)
    remediation_plan: str | None = Field(default=None, max_length=4_000)
    resolved_on: date | None = None
    prevention_tests: list[str] = Field(default_factory=list, max_length=20)
    verification_commands: list[str] = Field(default_factory=list, max_length=20)
    lessons: list[str] = Field(min_length=1, max_length=20)
    observed_metrics: dict[str, str | int | float | bool] = Field(
        default_factory=dict
    )
    tags: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_resolution(self) -> "FailureCase":
        if not self.real_observation:
            raise ValueError("M3-5 只允许收录真实观测案例")
        if self.contains_sensitive_data:
            raise ValueError("失败案例集不得包含敏感数据")
        if self.status in {
            FailureResolutionStatus.FIXED,
            FailureResolutionStatus.MITIGATED,
        }:
            if not self.resolution or not self.resolved_on:
                raise ValueError("已修复/已缓解案例必须记录措施和完成日期")
            if not self.prevention_tests:
                raise ValueError("已修复/已缓解案例必须关联防回归测试")
        if self.status == FailureResolutionStatus.OPEN and not self.remediation_plan:
            raise ValueError("未解决案例必须提供后续修复计划")
        if self.resolved_on and self.resolved_on < self.occurred_on:
            raise ValueError("resolved_on 不能早于 occurred_on")
        return self


class FailureCaseDataset(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dataset_id: str = Field(min_length=1, max_length=100)
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    updated_on: date
    description: str = Field(min_length=10, max_length=2_000)
    cases: list[FailureCase] = Field(min_length=5)

    @model_validator(mode="after")
    def validate_cases(self) -> "FailureCaseDataset":
        case_ids = [item.case_id for item in self.cases]
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("失败案例 case_id 不能重复")
        if not any(item.status == FailureResolutionStatus.OPEN for item in self.cases):
            raise ValueError("案例集应保留真实未解决风险，禁止伪造全部完美")
        return self


class FailureCaseValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    version: str
    case_count: int = Field(ge=5)
    category_counts: dict[str, int]
    severity_counts: dict[str, int]
    status_counts: dict[str, int]
    regression_test_count: int = Field(ge=0)
    local_source_count: int = Field(ge=0)
    valid: bool


def load_failure_case_dataset(
    path: Path = DEFAULT_FAILURE_CASE_DATASET,
) -> FailureCaseDataset:
    return FailureCaseDataset.model_validate_json(path.read_text(encoding="utf-8"))


def _project_file(relative_path: str) -> Path:
    candidate = (PROJECT_ROOT / relative_path).resolve()
    try:
        candidate.relative_to(PROJECT_ROOT.resolve())
    except ValueError as exc:
        raise ValueError(f"案例引用不能越过项目根目录: {relative_path}") from exc
    return candidate


def validate_failure_case_dataset(
    path: Path = DEFAULT_FAILURE_CASE_DATASET,
) -> FailureCaseValidation:
    dataset = load_failure_case_dataset(path)
    local_source_count = 0
    regression_tests: set[str] = set()
    for case in dataset.cases:
        for source in case.source_references:
            if source.kind != FailureSourceKind.LOCAL_FILE:
                continue
            source_path = _project_file(source.value)
            if not source_path.is_file():
                raise ValueError(f"案例 {case.case_id} 引用文件不存在: {source.value}")
            local_source_count += 1
        for test_reference in case.prevention_tests:
            test_path_text, separator, node_id = test_reference.partition("::")
            if not separator or not node_id:
                raise ValueError(
                    f"案例 {case.case_id} 测试引用必须为 path::test_name"
                )
            test_path = _project_file(test_path_text)
            if not test_path.is_file():
                raise ValueError(
                    f"案例 {case.case_id} 防回归测试文件不存在: {test_path_text}"
                )
            if f"def {node_id}(" not in test_path.read_text(encoding="utf-8"):
                raise ValueError(
                    f"案例 {case.case_id} 防回归测试节点不存在: {test_reference}"
                )
            regression_tests.add(test_reference)

    return FailureCaseValidation(
        dataset_id=dataset.dataset_id,
        version=dataset.version,
        case_count=len(dataset.cases),
        category_counts=dict(
            sorted(Counter(item.category.value for item in dataset.cases).items())
        ),
        severity_counts=dict(
            sorted(Counter(item.severity.value for item in dataset.cases).items())
        ),
        status_counts=dict(
            sorted(Counter(item.status.value for item in dataset.cases).items())
        ),
        regression_test_count=len(regression_tests),
        local_source_count=local_source_count,
        valid=True,
    )


def failure_dataset_json_schema() -> dict[str, object]:
    """供文档或外部工具导出当前强类型契约。"""

    return json.loads(json.dumps(FailureCaseDataset.model_json_schema()))
