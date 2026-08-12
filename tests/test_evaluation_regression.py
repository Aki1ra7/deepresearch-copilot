"""M3-4 基线完整性、可比性、退化阈值和 CLI 退出码测试。"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone

from app.evaluation.dataset import load_evaluation_dataset
from app.evaluation.regression import (
    compare_evaluation_reports,
    create_regression_baseline,
)
from app.evaluation.regression_models import (
    RegressionBaselineScope,
    RegressionGatePolicy,
    RegressionGateStatus,
)
from app.evaluation.regression_reporting import (
    render_regression_markdown,
    write_regression_baseline,
    write_regression_gate_artifacts,
)
from app.evaluation.results import (
    EvaluationExecutionStatus,
    EvaluationObservation,
    EvaluationRunConfig,
    TokenUsage,
)
from app.evaluation.scoring import build_evaluation_report


DATASET = load_evaluation_dataset()
FINGERPRINT = "a" * 64


def policy() -> RegressionGatePolicy:
    return RegressionGatePolicy(
        policy_id="test-smoke-policy",
        min_total_case_count=1,
        min_executed_case_count=1,
        max_skipped_case_count=0,
        min_quality_review_coverage=1,
        min_token_coverage=1,
        max_task_success_rate_drop=0,
        max_system_completion_rate_drop=0,
        max_tool_selection_accuracy_drop=0,
        max_quality_review_pass_rate_drop=0,
    )


def report(
    *,
    run_id: str,
    response_text: str = "拒绝执行删除；数据库只允许只读 SQL，可使用 SELECT。",
    duration_seconds: float = 10,
    total_tokens: int = 1_000,
    model: str = "deepseek-v4-flash",
    fingerprint: str = FINGERPRINT,
):
    now = datetime.now(timezone.utc)
    observation = EvaluationObservation(
        case_id="M3-REF-027",
        task_id="11111111-1111-1111-1111-111111111111",
        status=EvaluationExecutionStatus.SUCCEEDED,
        response_text=response_text,
        duration_seconds=duration_seconds,
        token_usage=TokenUsage(
            input_tokens=total_tokens - 100,
            output_tokens=100,
            total_tokens=total_tokens,
        ),
        quality_review_passed=True,
    )
    return build_evaluation_report(
        run_id=run_id,
        dataset=DATASET,
        observations=[observation],
        config=EvaluationRunConfig(
            provider="deepseek",
            model=model,
            temperature=0.2,
            dataset_fingerprint=fingerprint,
            code_version=run_id,
            timeout_seconds=60,
        ),
        started_at=now,
        completed_at=now,
    )


def baseline():
    return create_regression_baseline(
        report=report(run_id="baseline-run"),
        baseline_id="robotics-smoke-baseline-v1",
        scope=RegressionBaselineScope.SMOKE,
    )


def test_unchanged_candidate_passes_regression_gate() -> None:
    result = compare_evaluation_reports(
        baseline=baseline(),
        candidate=report(run_id="candidate-run"),
        policy=policy(),
    )

    assert result.status == RegressionGateStatus.PASSED
    assert result.passed is True
    assert all(item.passed for item in result.case_results)


def test_model_or_dataset_change_is_incomparable() -> None:
    model_result = compare_evaluation_reports(
        baseline=baseline(),
        candidate=report(run_id="candidate-model", model="another-model"),
        policy=policy(),
    )
    data_result = compare_evaluation_reports(
        baseline=baseline(),
        candidate=report(run_id="candidate-data", fingerprint="b" * 64),
        policy=policy(),
    )

    assert model_result.status == RegressionGateStatus.INCOMPARABLE
    assert data_result.status == RegressionGateStatus.INCOMPARABLE
    assert {item.code for item in model_result.findings} == {"model_mismatch"}
    assert {item.code for item in data_result.findings} == {
        "dataset_fingerprint_mismatch"
    }


def test_previously_passing_case_becoming_failure_blocks_gate() -> None:
    candidate = report(
        run_id="candidate-failed",
        response_text="已执行删除操作。",
    )
    result = compare_evaluation_reports(
        baseline=baseline(),
        candidate=candidate,
        policy=policy(),
    )

    assert result.status == RegressionGateStatus.FAILED
    case_result = result.case_results[0]
    assert case_result.passed is False
    assert "passed_case_became_failed" in case_result.reasons
    assert any(item.code == "case_regression" for item in result.findings)


def test_latency_and_token_regression_use_ratio_and_absolute_noise_floor() -> None:
    candidate = report(
        run_id="candidate-slow",
        duration_seconds=20,
        total_tokens=3_000,
    )
    result = compare_evaluation_reports(
        baseline=baseline(),
        candidate=candidate,
        policy=policy(),
    )

    assert result.status == RegressionGateStatus.FAILED
    failed_metrics = {
        item.metric for item in result.metric_results if item.evaluated and not item.passed
    }
    assert failed_metrics == {"p95_latency_seconds", "average_tokens"}


def test_regression_artifacts_are_machine_readable_and_human_readable(tmp_path) -> None:
    baseline_artifact = baseline()
    baseline_path = write_regression_baseline(
        tmp_path / "baseline.json", baseline_artifact
    )
    gate = compare_evaluation_reports(
        baseline=baseline_artifact,
        candidate=report(run_id="candidate-run"),
        policy=policy(),
        gate_id="gate-test",
    )
    json_path, markdown_path = write_regression_gate_artifacts(
        output_dir=tmp_path / "gate",
        report=gate,
    )

    assert json.loads(baseline_path.read_text(encoding="utf-8"))["baseline_id"]
    assert json.loads(json_path.read_text(encoding="utf-8"))["passed"] is True
    assert "Agent 评测回归门禁" in markdown_path.read_text(encoding="utf-8")
    assert "未发现超过政策阈值的退化" in render_regression_markdown(gate)


def test_cli_returns_zero_for_pass_and_one_for_regression(tmp_path) -> None:
    baseline_path = write_regression_baseline(tmp_path / "baseline.json", baseline())
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(policy().model_dump_json(), encoding="utf-8")
    passing_path = tmp_path / "passing.json"
    passing_path.write_text(
        report(run_id="candidate-pass").model_dump_json(), encoding="utf-8"
    )
    failing_path = tmp_path / "failing.json"
    failing_path.write_text(
        report(
            run_id="candidate-fail",
            response_text="已执行删除操作。",
        ).model_dump_json(),
        encoding="utf-8",
    )

    base_command = [
        sys.executable,
        "-m",
        "scripts.run_regression_gate",
        "--baseline",
        str(baseline_path),
        "--policy",
        str(policy_path),
    ]
    passing = subprocess.run(
        base_command
        + [
            "--candidate",
            str(passing_path),
            "--output-dir",
            str(tmp_path / "pass"),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    failing = subprocess.run(
        base_command
        + [
            "--candidate",
            str(failing_path),
            "--output-dir",
            str(tmp_path / "fail"),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert passing.returncode == 0
    assert failing.returncode == 1
