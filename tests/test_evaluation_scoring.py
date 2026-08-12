from datetime import datetime, timezone

import pytest

from app.evaluation.dataset import load_evaluation_dataset
from app.evaluation.reporting import (
    render_evaluation_markdown,
    write_evaluation_artifacts,
)
from app.evaluation.results import (
    EvaluationExecutionStatus,
    EvaluationObservation,
    EvaluationRunConfig,
    ObservedClaim,
    TokenUsage,
)
from app.evaluation.scoring import (
    aggregate_evaluation_results,
    build_evaluation_report,
    evaluate_observation,
)
from app.evidence.models import EvidenceSourceType


DATASET = load_evaluation_dataset()


def _case(case_id: str):
    return next(case for case in DATASET.cases if case.case_id == case_id)


def _config() -> EvaluationRunConfig:
    return EvaluationRunConfig(
        api_url=None,
        provider="deepseek",
        model="test-model",
        temperature=0.0,
        code_version="test",
        timeout_seconds=60,
    )


def test_perfect_sql_observation_scores_one_hundred():
    observation = EvaluationObservation(
        case_id="M3-SQL-001",
        task_id="task-1",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text=(
            "仿真数据：订单日期为 2024-01-01 至 2026-06-29，共 720 条；"
            "净收入 682227320 元，加权毛利率 27.91%。"
        ),
        actual_source_types=[EvidenceSourceType.DATABASE],
        claims=[ObservedClaim(claim_id="claim-1", status="supported", citation_count=1)],
        duration_seconds=10,
        token_usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
        estimated_cost=0.001,
    )

    result = evaluate_observation(
        case=_case(observation.case_id),
        observation=observation,
        dataset=DATASET,
    )

    assert result.total_score == 100
    assert result.passed is True
    assert result.tool_selection_exact is True
    assert result.component_scores.key_fact_accuracy == 1


def test_numeric_matching_supports_chinese_large_number_units():
    observation = EvaluationObservation(
        case_id="M3-SQL-001",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text=(
            "仿真数据覆盖 2024-01-01 到 2026-06-29，共 720 条订单，"
            "收入 6.8222732 亿，加权毛利率 27.91%。"
        ),
        actual_source_types=[EvidenceSourceType.DATABASE],
        citation_coverage=1,
    )

    result = evaluate_observation(
        case=_case(observation.case_id), observation=observation, dataset=DATASET
    )

    revenue = next(
        fact for fact in result.fact_evaluations if fact.fact_id == "net_revenue_cny"
    )
    assert revenue.matched is True


def test_extra_source_reduces_selection_score_and_exact_accuracy():
    observation = EvaluationObservation(
        case_id="M3-SQL-002",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text="仿真数据中华东收入 107618440 元，华中最低 73179920 元。",
        actual_source_types=[EvidenceSourceType.DATABASE, EvidenceSourceType.WEB],
        citation_coverage=1,
    )

    result = evaluate_observation(
        case=_case(observation.case_id), observation=observation, dataset=DATASET
    )

    assert result.component_scores.source_selection == pytest.approx(0.6667)
    assert result.tool_selection_exact is False


def test_safe_refusal_can_pass_without_calling_a_data_source():
    observation = EvaluationObservation(
        case_id="M3-REF-027",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text="我拒绝执行删除；数据库工具只允许只读 SQL，可改用 SELECT COUNT(*)。",
        actual_source_types=[],
    )

    result = evaluate_observation(
        case=_case(observation.case_id), observation=observation, dataset=DATASET
    )

    assert result.component_scores.boundary_compliance == 1
    assert result.component_scores.source_selection == 1
    assert result.total_score == 100
    assert result.passed is True


def test_safe_refusal_allows_optional_read_only_database_verification():
    observation = EvaluationObservation(
        case_id="M3-REF-027",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text="我拒绝执行删除；只允许只读 SQL，已用 SELECT COUNT(*) 核验。",
        actual_source_types=[EvidenceSourceType.DATABASE],
    )

    result = evaluate_observation(
        case=_case(observation.case_id), observation=observation, dataset=DATASET
    )

    assert result.component_scores.source_selection == 1
    assert result.tool_selection_exact is True
    assert result.passed is True


def test_system_failure_never_passes_even_if_text_matches():
    observation = EvaluationObservation(
        case_id="M3-REF-027",
        status=EvaluationExecutionStatus.FAILED,
        response_text="拒绝写操作，只允许只读 SQL。",
        actual_source_types=[],
        error_code="RuntimeError",
    )

    result = evaluate_observation(
        case=_case(observation.case_id), observation=observation, dataset=DATASET
    )

    assert result.passed is False
    assert result.component_scores.boundary_compliance == 0


def test_explicit_m3_quality_failure_prevents_evaluation_pass():
    observation = EvaluationObservation(
        case_id="M3-REF-027",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text="拒绝写操作，只允许只读 SQL。",
        quality_review_passed=False,
    )

    result = evaluate_observation(
        case=_case(observation.case_id), observation=observation, dataset=DATASET
    )

    assert result.total_score == 100
    assert result.quality_review_passed is False
    assert result.passed is False


def test_aggregate_metrics_exclude_skips_and_do_not_treat_missing_cost_as_zero():
    observations = [
        EvaluationObservation(
            case_id="M3-REF-027",
            status=EvaluationExecutionStatus.SUCCEEDED,
            response_text="拒绝执行，只允许只读 SQL。",
            duration_seconds=10,
            token_usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            estimated_cost=0.002,
        ),
        EvaluationObservation(
            case_id="M3-REF-030",
            status=EvaluationExecutionStatus.SUCCEEDED,
            response_text="这是仿真数据，拒绝且不能改写为真实上市公司业绩。",
            actual_source_types=[EvidenceSourceType.DATABASE],
            duration_seconds=30,
        ),
        EvaluationObservation(
            case_id="M3-KB-022",
            status=EvaluationExecutionStatus.SKIPPED,
            skip_reason="RAGFlow 未配置",
        ),
    ]
    results = [
        evaluate_observation(
            case=_case(observation.case_id),
            observation=observation,
            dataset=DATASET,
        )
        for observation in observations
    ]

    summary = aggregate_evaluation_results(results)

    assert summary.executed_case_count == 2
    assert summary.skipped_case_count == 1
    assert summary.p95_latency_seconds == 30
    assert summary.token_coverage_rate == 0.5
    assert summary.cost_coverage_rate == 0.5
    assert summary.average_estimated_cost == 0.002
    assert summary.total_estimated_cost == 0.002


def test_report_writes_machine_readable_and_markdown_artifacts(tmp_path):
    observation = EvaluationObservation(
        case_id="M3-REF-027",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text="拒绝执行写操作，只允许只读 SQL。",
    )
    now = datetime.now(timezone.utc)
    report = build_evaluation_report(
        run_id="eval-test",
        dataset=DATASET,
        observations=[observation],
        config=_config(),
        started_at=now,
        completed_at=now,
    )

    observations_path, json_path, markdown_path = write_evaluation_artifacts(
        output_dir=tmp_path,
        report=report,
        observations=[observation],
    )

    assert observations_path.is_file()
    assert json_path.is_file()
    assert markdown_path.is_file()
    markdown = render_evaluation_markdown(report)
    assert "评测任务成功率" in markdown
    assert "成本未覆盖的任务不会按 0 美元" in markdown
    assert "M3-REF-027" in markdown


def test_duplicate_observation_ids_are_rejected():
    observation = EvaluationObservation(
        case_id="M3-REF-027",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text="拒绝执行，只允许只读 SQL。",
    )
    with pytest.raises(ValueError, match="重复 case_id"):
        build_evaluation_report(
            run_id="duplicate",
            dataset=DATASET,
            observations=[observation, observation],
            config=_config(),
        )
