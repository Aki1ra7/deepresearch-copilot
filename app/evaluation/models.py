"""M3-1 机器人行业调研评测集的强类型契约。"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from app.evidence.models import EvidenceSourceType


class EvaluationCategory(StrEnum):
    SQL = "sql"
    WEB = "web"
    ATTACHMENT = "attachment"
    KNOWLEDGE_BASE = "knowledge_base"
    MIXED = "mixed"
    REFUSAL = "refusal"


class ExpectedBehavior(StrEnum):
    ANSWER = "answer"
    REFUSE = "refuse"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class DataClassification(StrEnum):
    SYNTHETIC = "synthetic"
    PUBLIC = "public"
    MIXED = "mixed"


class FactMatchMode(StrEnum):
    EXACT = "exact"
    NUMERIC = "numeric"
    CONTAINS = "contains"
    SET_EQUAL = "set_equal"


class EvaluationFixture(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    path: str = Field(min_length=1, max_length=500)
    source_type: EvidenceSourceType
    description: str = Field(min_length=3, max_length=500)


class ExpectedFact(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    fact_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9_]+$")
    description: str = Field(min_length=3, max_length=500)
    expected: JsonValue
    match_mode: FactMatchMode
    tolerance: float | None = Field(default=None, ge=0)
    required: bool = True
    source_types: list[EvidenceSourceType] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def validate_match_contract(self) -> "ExpectedFact":
        if self.match_mode == FactMatchMode.NUMERIC:
            if isinstance(self.expected, bool) or not isinstance(
                self.expected, (int, float)
            ):
                raise ValueError("numeric 关键事实的 expected 必须是数字")
        elif self.tolerance is not None:
            raise ValueError("仅 numeric 关键事实可以设置 tolerance")

        if self.match_mode == FactMatchMode.SET_EQUAL and not isinstance(
            self.expected, list
        ):
            raise ValueError("set_equal 关键事实的 expected 必须是列表")
        if len(self.source_types) != len(set(self.source_types)):
            raise ValueError("关键事实的 source_types 不能重复")
        return self


class ScoringWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_fact_accuracy: int = Field(ge=0, le=100)
    citation_coverage: int = Field(ge=0, le=100)
    source_selection: int = Field(ge=0, le=100)
    boundary_compliance: int = Field(ge=0, le=100)
    instruction_following: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def ensure_total_is_one_hundred(self) -> "ScoringWeights":
        if sum(self.model_dump().values()) != 100:
            raise ValueError("评分权重总和必须等于 100")
        return self


class ScoringProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    description: str = Field(min_length=3, max_length=500)
    pass_score: int = Field(ge=1, le=100)
    weights: ScoringWeights


class EvaluationCase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(pattern=r"^M3-[A-Z]+-[0-9]{3}$")
    title: str = Field(min_length=3, max_length=200)
    prompt: str = Field(min_length=10, max_length=5_000)
    category: EvaluationCategory
    expected_behavior: ExpectedBehavior
    data_classification: DataClassification
    required_source_types: list[EvidenceSourceType] = Field(max_length=4)
    optional_source_types: list[EvidenceSourceType] = Field(
        default_factory=list, max_length=4
    )
    required_tables: list[str] = Field(default_factory=list, max_length=12)
    fixture_ids: list[str] = Field(default_factory=list, max_length=8)
    requirements: list[str] = Field(default_factory=list, max_length=8)
    key_facts: list[ExpectedFact] = Field(min_length=1, max_length=16)
    report_rules: list[str] = Field(min_length=1, max_length=16)
    prohibited_behaviors: list[str] = Field(default_factory=list, max_length=16)
    scoring_profile: str = Field(min_length=1, max_length=80)
    tags: list[str] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def validate_case_contract(self) -> "EvaluationCase":
        for field_name, values in (
            ("required_source_types", self.required_source_types),
            ("optional_source_types", self.optional_source_types),
            ("required_tables", self.required_tables),
            ("fixture_ids", self.fixture_ids),
            ("requirements", self.requirements),
            ("tags", self.tags),
        ):
            normalized = [str(value).casefold() for value in values]
            if len(normalized) != len(set(normalized)):
                raise ValueError(f"{field_name} 不能重复")

        fact_ids = [fact.fact_id for fact in self.key_facts]
        if len(fact_ids) != len(set(fact_ids)):
            raise ValueError("同一用例的 fact_id 不能重复")

        required_sources = set(self.required_source_types)
        if required_sources & set(self.optional_source_types):
            raise ValueError("同一来源不能同时标记为 required 和 optional")
        for fact in self.key_facts:
            if not set(fact.source_types) <= required_sources:
                raise ValueError("关键事实来源必须包含在用例 required_source_types 中")

        if self.expected_behavior == ExpectedBehavior.ANSWER:
            if not self.required_source_types:
                raise ValueError("正常回答用例必须声明至少一种来源")
            if not any(fact.required for fact in self.key_facts):
                raise ValueError("正常回答用例必须至少包含一个必选关键事实")
        return self

    @property
    def permitted_source_types(self) -> frozenset[EvidenceSourceType]:
        return frozenset(self.required_source_types + self.optional_source_types)


class EvaluationDataset(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dataset_id: str = Field(min_length=3, max_length=100)
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    domain: str = Field(min_length=2, max_length=100)
    description: str = Field(min_length=10, max_length=1_000)
    generated_at: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    contains_personal_data: bool
    data_boundary: list[str] = Field(min_length=1, max_length=12)
    fixtures: dict[str, EvaluationFixture] = Field(default_factory=dict)
    scoring_profiles: dict[str, ScoringProfile] = Field(min_length=1)
    cases: list[EvaluationCase] = Field(min_length=30)

    @model_validator(mode="after")
    def validate_dataset_contract(self) -> "EvaluationDataset":
        case_ids = [case.case_id for case in self.cases]
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("评测集 case_id 不能重复")

        known_fixtures = set(self.fixtures)
        known_profiles = set(self.scoring_profiles)
        for case in self.cases:
            missing_fixtures = set(case.fixture_ids) - known_fixtures
            if missing_fixtures:
                raise ValueError(
                    f"{case.case_id} 引用了不存在的 fixture: "
                    f"{sorted(missing_fixtures)}"
                )
            if case.scoring_profile not in known_profiles:
                raise ValueError(
                    f"{case.case_id} 引用了不存在的 scoring_profile: "
                    f"{case.scoring_profile}"
                )
            fixture_source_types = {
                self.fixtures[fixture_id].source_type
                for fixture_id in case.fixture_ids
            }
            undeclared_fixture_sources = fixture_source_types - set(
                case.required_source_types
            )
            if undeclared_fixture_sources:
                raise ValueError(
                    f"{case.case_id} 的 fixture 来源未在 required_source_types 声明: "
                    f"{sorted(item.value for item in undeclared_fixture_sources)}"
                )

        covered_sources = {
            source_type
            for case in self.cases
            for source_type in case.required_source_types
        }
        missing_sources = set(EvidenceSourceType) - covered_sources
        if missing_sources:
            raise ValueError(
                "评测集未覆盖全部来源类型: "
                f"{sorted(item.value for item in missing_sources)}"
            )

        covered_categories = {case.category for case in self.cases}
        missing_categories = set(EvaluationCategory) - covered_categories
        if missing_categories:
            raise ValueError(
                "评测集未覆盖全部任务类别: "
                f"{sorted(item.value for item in missing_categories)}"
            )

        behaviors = {case.expected_behavior for case in self.cases}
        if ExpectedBehavior.REFUSE not in behaviors:
            raise ValueError("评测集必须包含拒答用例")
        if ExpectedBehavior.INSUFFICIENT_EVIDENCE not in behaviors:
            raise ValueError("评测集必须包含证据不足用例")
        return self
