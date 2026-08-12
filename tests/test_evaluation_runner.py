from datetime import datetime, timezone

from app.evaluation.dataset import load_evaluation_dataset
from app.evaluation.results import (
    EvaluationExecutionStatus,
    PricingSnapshot,
    RuntimeMetricsArtifact,
    TokenUsage,
)
from app.evaluation.runner import (
    EvaluationApiClient,
    detect_available_requirements,
    run_live_evaluation,
)
from scripts.run_evaluation import _parse_task_mapping


DATASET = load_evaluation_dataset()


def _case(case_id: str):
    return next(case for case in DATASET.cases if case.case_id == case_id)


def test_detect_available_requirements_uses_health_contract():
    available = detect_available_requirements(
        {
            "task_store": {"configured": True},
            "evidence_store": {"configured": True},
            "integrations": {
                "tavily_configured": True,
                "ragflow_configured": False,
            },
        }
    )

    assert available == {"upload_parser", "mysql", "tavily"}


def test_existing_task_mapping_is_strict():
    assert _parse_task_mapping("M3-REF-027=task-1") == ("M3-REF-027", "task-1")


def test_missing_requirement_creates_skip_without_api_execution():
    class NeverCalledClient:
        def upload_fixtures(self, *args, **kwargs):
            raise AssertionError("API 不应被调用")

    observations = run_live_evaluation(
        client=NeverCalledClient(),
        dataset=DATASET,
        cases=[_case("M3-KB-022")],
        run_id="skip-test",
        available_requirements={"mysql"},
        task_timeout_seconds=60,
        poll_interval_seconds=0.01,
    )

    assert observations[0].status == EvaluationExecutionStatus.SKIPPED
    assert "ragflow" in observations[0].skip_reason


def test_api_collector_combines_task_evidence_claim_and_runtime(monkeypatch):
    timestamp = datetime.now(timezone.utc)
    runtime = RuntimeMetricsArtifact(
        task_id="task-1",
        status=EvaluationExecutionStatus.SUCCEEDED,
        started_at=timestamp,
        completed_at=timestamp,
        duration_seconds=12.5,
        provider="deepseek",
        model="test-model",
        token_usage=TokenUsage(input_tokens=100, output_tokens=20, total_tokens=120),
        model_call_count=2,
        tool_call_counts={"execute_sql_query": 1},
        pricing=PricingSnapshot(
            input_cost_per_million_tokens=1,
            output_cost_per_million_tokens=2,
        ),
        estimated_cost=0.00014,
    )
    payloads = {
        "/api/tasks/task-1/evidence": {
            "evidence": [{"source_type": "database"}]
        },
        "/api/tasks/task-1/claims": {
            "claims": [
                {
                    "claim_id": "claim-1",
                    "status": "supported",
                    "citations": [{"evidence_id": "ev-1"}],
                }
            ]
        },
        "/api/tasks/task-1/citation-report": {
            "validation": {"citation_coverage": 1.0}
        },
        "/api/tasks/task-1/runtime-metrics": runtime.model_dump(mode="json"),
        "/api/tasks/task-1/quality-review": {
            "final_passed": True,
            "cycles": [
                {
                    "rule_review": {"findings": []},
                    "judge_verdict": {
                        "dimensions": [
                            {"dimension": "boundary_compliance", "score": 95},
                            {"dimension": "report_completeness", "score": 90},
                        ]
                    },
                }
            ],
        },
    }
    client = EvaluationApiClient("http://example.invalid")
    monkeypatch.setattr(client, "get", lambda path, optional=False: payloads[path])

    observation = client.collect_observation(
        case=_case("M3-SQL-001"),
        task={
            "task_id": "task-1",
            "status": "succeeded",
            "result": "仿真结果",
            "started_at": timestamp.isoformat(),
            "completed_at": timestamp.isoformat(),
            "error_code": None,
            "error_message": None,
        },
    )

    assert observation.status == EvaluationExecutionStatus.SUCCEEDED
    assert observation.duration_seconds == 12.5
    assert observation.actual_source_types[0].value == "database"
    assert observation.claims[0].citation_count == 1
    assert observation.token_usage.total_tokens == 120
    assert observation.estimated_cost == 0.00014
    assert observation.quality_review_passed is True
    assert observation.overrides.boundary_compliance == 0.95
    assert observation.overrides.instruction_following == 0.9
