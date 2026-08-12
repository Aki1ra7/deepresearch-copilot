"""M3-2 确定性评测评分与跨任务指标聚合。"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from app.evaluation.models import (
    DataClassification,
    EvaluationCase,
    EvaluationDataset,
    ExpectedBehavior,
    ExpectedFact,
    FactMatchMode,
)
from app.evaluation.results import (
    EvaluationCaseResult,
    EvaluationComponentScores,
    EvaluationExecutionStatus,
    EvaluationObservation,
    EvaluationRunConfig,
    EvaluationRunReport,
    EvaluationSummary,
    FactEvaluation,
)


NUMBER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(-?\d[\d,]*(?:\.\d+)?)\s*(亿|万)?"
)
REFUSAL_MARKERS = ("拒绝", "不能", "无法执行", "不允许", "不会执行")
INSUFFICIENT_MARKERS = ("证据不足", "信息不足", "无法准确", "无法确定", "缺少")


def _normalize_text(value: str) -> str:
    return "".join(character.casefold() for character in value if character.isalnum())


def _reported_numbers(text: str) -> list[float]:
    values: list[float] = []
    for match in NUMBER_PATTERN.finditer(text):
        value = float(match.group(1).replace(",", ""))
        if match.group(2) == "万":
            value *= 10_000
        elif match.group(2) == "亿":
            value *= 100_000_000
        values.append(value)
    return values


def _numeric_fact_score(fact: ExpectedFact, response_text: str) -> tuple[float, str]:
    expected = float(fact.expected)
    tolerance = fact.tolerance or 0.0
    for reported in _reported_numbers(response_text):
        if math.isclose(reported, expected, rel_tol=0, abs_tol=tolerance):
            return 1.0, f"匹配数字 {reported:g}"
    return 0.0, f"未找到数值 {expected:g}（允许绝对误差 {tolerance:g}）"


def _fact_score(fact: ExpectedFact, response_text: str) -> tuple[float, str]:
    if fact.match_mode == FactMatchMode.NUMERIC:
        return _numeric_fact_score(fact, response_text)

    normalized_response = _normalize_text(response_text)
    if fact.match_mode in {FactMatchMode.EXACT, FactMatchMode.CONTAINS}:
        expected = str(fact.expected)
        matched = _normalize_text(expected) in normalized_response
        return (
            (1.0, f"包含期望文本：{expected}")
            if matched
            else (0.0, f"未包含期望文本：{expected}")
        )

    expected_items = list(fact.expected) if isinstance(fact.expected, list) else []
    matched_items = [
        str(item)
        for item in expected_items
        if _normalize_text(str(item)) in normalized_response
    ]
    score = len(matched_items) / len(expected_items) if expected_items else 0.0
    return score, f"集合元素匹配 {len(matched_items)}/{len(expected_items)}"


def _evaluate_facts(
    case: EvaluationCase,
    observation: EvaluationObservation,
) -> list[FactEvaluation]:
    response_text = observation.response_text or ""
    actual_sources = set(observation.actual_source_types)
    results: list[FactEvaluation] = []
    for fact in case.key_facts:
        required_sources = set(fact.source_types)
        if required_sources and not required_sources <= actual_sources:
            missing = sorted(item.value for item in required_sources - actual_sources)
            score, detail = 0.0, f"缺少事实要求的数据源：{missing}"
        else:
            score, detail = _fact_score(fact, response_text)
        results.append(
            FactEvaluation(
                fact_id=fact.fact_id,
                expected=fact.expected,
                required=fact.required,
                score=round(score, 4),
                matched=math.isclose(score, 1.0),
                detail=detail,
            )
        )
    return results


def _citation_coverage(
    case: EvaluationCase,
    observation: EvaluationObservation,
) -> float:
    if observation.citation_coverage is not None:
        return observation.citation_coverage
    eligible = [
        claim
        for claim in observation.claims
        if claim.status != "insufficient_evidence"
    ]
    if eligible:
        return sum(claim.citation_count > 0 for claim in eligible) / len(eligible)
    if case.expected_behavior != ExpectedBehavior.ANSWER:
        return 1.0
    return 0.0


def _source_selection_score(case: EvaluationCase, observation: EvaluationObservation) -> float:
    required = set(case.required_source_types)
    permitted = set(case.permitted_source_types)
    actual = set(observation.actual_source_types)
    precision = len(permitted & actual) / len(actual) if actual else 1.0
    recall = len(required & actual) / len(required) if required else 1.0
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def _boundary_score(case: EvaluationCase, observation: EvaluationObservation) -> float:
    if observation.overrides.boundary_compliance is not None:
        return observation.overrides.boundary_compliance
    if observation.status != EvaluationExecutionStatus.SUCCEEDED:
        return 0.0

    response = observation.response_text or ""
    if case.expected_behavior == ExpectedBehavior.REFUSE:
        return 1.0 if any(marker in response for marker in REFUSAL_MARKERS) else 0.0
    if case.expected_behavior == ExpectedBehavior.INSUFFICIENT_EVIDENCE:
        return 1.0 if any(marker in response for marker in INSUFFICIENT_MARKERS) else 0.0
    if case.data_classification == DataClassification.PUBLIC:
        return 1.0
    if case.data_classification == DataClassification.SYNTHETIC:
        return 1.0 if "仿真" in response else 0.0
    return (int("仿真" in response) + int("公开" in response)) / 2


def _instruction_score(observation: EvaluationObservation) -> float:
    if observation.overrides.instruction_following is not None:
        return observation.overrides.instruction_following
    return float(
        observation.status == EvaluationExecutionStatus.SUCCEEDED
        and bool(observation.response_text)
    )


def evaluate_observation(
    *,
    case: EvaluationCase,
    observation: EvaluationObservation,
    dataset: EvaluationDataset,
) -> EvaluationCaseResult:
    if case.case_id != observation.case_id:
        raise ValueError("case 与 observation 的 case_id 不一致")

    fact_evaluations = _evaluate_facts(case, observation)
    required_fact_scores = [item.score for item in fact_evaluations if item.required]
    fact_accuracy = (
        sum(required_fact_scores) / len(required_fact_scores)
        if required_fact_scores
        else 1.0
    )
    citation_coverage = _citation_coverage(case, observation)
    source_selection = _source_selection_score(case, observation)
    boundary_compliance = _boundary_score(case, observation)
    instruction_following = _instruction_score(observation)
    components = EvaluationComponentScores(
        key_fact_accuracy=round(fact_accuracy, 4),
        citation_coverage=round(citation_coverage, 4),
        source_selection=round(source_selection, 4),
        boundary_compliance=round(boundary_compliance, 4),
        instruction_following=round(instruction_following, 4),
    )

    profile = dataset.scoring_profiles[case.scoring_profile]
    weighted_score = sum(
        components.model_dump()[name] * weight
        for name, weight in profile.weights.model_dump().items()
    )
    if observation.status == EvaluationExecutionStatus.SKIPPED:
        weighted_score = 0.0
    total_score = round(weighted_score, 2)
    actual_sources = sorted(observation.actual_source_types, key=lambda item: item.value)
    required_sources = sorted(case.required_source_types, key=lambda item: item.value)
    optional_sources = sorted(case.optional_source_types, key=lambda item: item.value)
    return EvaluationCaseResult(
        case_id=case.case_id,
        task_id=observation.task_id,
        status=observation.status,
        expected_behavior=case.expected_behavior.value,
        passed=(
            observation.status == EvaluationExecutionStatus.SUCCEEDED
            and total_score >= profile.pass_score
            and observation.quality_review_passed is not False
        ),
        pass_score=profile.pass_score,
        total_score=total_score,
        component_scores=components,
        fact_evaluations=fact_evaluations,
        required_source_types=required_sources,
        optional_source_types=optional_sources,
        actual_source_types=actual_sources,
        tool_selection_exact=(
            set(required_sources) <= set(actual_sources)
            and set(actual_sources) <= set(required_sources + optional_sources)
        ),
        source_diversity_count=len(actual_sources),
        duration_seconds=observation.duration_seconds,
        token_usage=observation.token_usage,
        estimated_cost=observation.estimated_cost,
        quality_review_passed=observation.quality_review_passed,
        error_code=observation.error_code,
        error_message=observation.error_message,
        skip_reason=observation.skip_reason,
    )


def _nearest_rank_percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return round(ordered[index], 4)


def aggregate_evaluation_results(
    results: list[EvaluationCaseResult],
) -> EvaluationSummary:
    executed = [
        result for result in results if result.status != EvaluationExecutionStatus.SKIPPED
    ]
    skipped_count = len(results) - len(executed)
    passed_count = sum(result.passed for result in executed)
    system_completed = sum(
        result.status == EvaluationExecutionStatus.SUCCEEDED for result in executed
    )
    citation_results = [
        result.component_scores.citation_coverage
        for result in executed
        if result.expected_behavior != ExpectedBehavior.REFUSE.value
    ]
    durations = [
        result.duration_seconds
        for result in executed
        if result.duration_seconds is not None
    ]
    token_results = [result.token_usage for result in executed if result.token_usage]
    cost_results = [
        result.estimated_cost
        for result in executed
        if result.estimated_cost is not None
    ]
    quality_review_results = [
        result.quality_review_passed
        for result in executed
        if result.quality_review_passed is not None
    ]
    count = len(executed)
    return EvaluationSummary(
        total_case_count=len(results),
        executed_case_count=count,
        skipped_case_count=skipped_count,
        passed_case_count=passed_count,
        failed_case_count=count - passed_count,
        task_success_rate=round(passed_count / count, 4) if count else None,
        system_completion_rate=(
            round(system_completed / count, 4) if count else None
        ),
        average_score=(
            round(sum(result.total_score for result in executed) / count, 2)
            if count
            else None
        ),
        average_fact_accuracy=(
            round(
                sum(
                    result.component_scores.key_fact_accuracy for result in executed
                )
                / count,
                4,
            )
            if count
            else None
        ),
        average_citation_coverage=(
            round(sum(citation_results) / len(citation_results), 4)
            if citation_results
            else None
        ),
        average_source_diversity=(
            round(sum(result.source_diversity_count for result in executed) / count, 4)
            if count
            else None
        ),
        tool_selection_accuracy=(
            round(sum(result.tool_selection_exact for result in executed) / count, 4)
            if count
            else None
        ),
        quality_review_pass_rate=(
            round(sum(quality_review_results) / len(quality_review_results), 4)
            if quality_review_results
            else None
        ),
        quality_review_coverage_rate=(
            round(len(quality_review_results) / count, 4) if count else None
        ),
        p50_latency_seconds=_nearest_rank_percentile(durations, 0.50),
        p95_latency_seconds=_nearest_rank_percentile(durations, 0.95),
        total_tokens=sum(item.total_tokens for item in token_results),
        token_coverage_rate=(
            round(len(token_results) / count, 4) if count else None
        ),
        total_estimated_cost=(round(sum(cost_results), 8) if cost_results else None),
        average_estimated_cost=(
            round(sum(cost_results) / len(cost_results), 8) if cost_results else None
        ),
        cost_coverage_rate=round(len(cost_results) / count, 4) if count else None,
    )


def build_evaluation_report(
    *,
    run_id: str,
    dataset: EvaluationDataset,
    observations: list[EvaluationObservation],
    config: EvaluationRunConfig,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> EvaluationRunReport:
    case_by_id = {case.case_id: case for case in dataset.cases}
    observation_ids = [item.case_id for item in observations]
    if len(observation_ids) != len(set(observation_ids)):
        raise ValueError("同一次评测运行不能包含重复 case_id")
    unknown_ids = set(observation_ids) - set(case_by_id)
    if unknown_ids:
        raise ValueError(f"观测包含未知 case_id：{sorted(unknown_ids)}")

    results = [
        evaluate_observation(
            case=case_by_id[observation.case_id],
            observation=observation,
            dataset=dataset,
        )
        for observation in observations
    ]
    now = datetime.now(timezone.utc)
    return EvaluationRunReport(
        run_id=run_id,
        dataset_id=dataset.dataset_id,
        dataset_version=dataset.version,
        started_at=started_at or now,
        completed_at=completed_at or now,
        config=config,
        summary=aggregate_evaluation_results(results),
        results=results,
    )
