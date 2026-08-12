"""创建 M3-4 版本化基线，或比较候选评测并以退出码执行门禁。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.evaluation.dataset import PROJECT_ROOT
from app.evaluation.regression import (
    compare_evaluation_reports,
    create_regression_baseline,
    evaluation_report_digest,
)
from app.evaluation.regression_models import (
    RegressionBaselineArtifact,
    RegressionBaselineScope,
    RegressionGatePolicy,
    RegressionGateStatus,
)
from app.evaluation.regression_reporting import (
    write_regression_baseline,
    write_regression_gate_artifacts,
)
from app.evaluation.results import EvaluationRunReport


DEFAULT_POLICY = (
    PROJECT_ROOT
    / "data"
    / "robotics_demo"
    / "evaluation"
    / "regression_policy_v1.json"
)


def _load_model(path: Path, model_type):
    return model_type.model_validate_json(path.read_text(encoding="utf-8"))


def _load_baseline(path: Path) -> RegressionBaselineArtifact:
    baseline = _load_model(path, RegressionBaselineArtifact)
    if baseline.source_report_sha256 != evaluation_report_digest(baseline.report):
        raise ValueError("回归基线中嵌的评测报告与 SHA-256 不一致")
    return baseline


def _new_gate_id() -> str:
    return "regression-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def main() -> None:
    parser = argparse.ArgumentParser(description="M3-4 Agent 评测回归门禁")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--create-baseline-from",
        type=Path,
        metavar="EVALUATION_REPORT",
        help="从已验证 evaluation_report.json 创建不可变基线",
    )
    mode.add_argument(
        "--candidate",
        type=Path,
        metavar="EVALUATION_REPORT",
        help="将候选 evaluation_report.json 与 --baseline 比较",
    )
    parser.add_argument("--baseline", type=Path, help="版本化基线 JSON")
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--baseline-id", help="创建基线时必填")
    parser.add_argument(
        "--scope",
        choices=[item.value for item in RegressionBaselineScope],
        default=RegressionBaselineScope.FULL.value,
    )
    parser.add_argument("--notes", default=None)
    parser.add_argument("--output", type=Path, help="基线输出文件")
    parser.add_argument("--output-dir", type=Path, help="门禁报告输出目录")
    parser.add_argument("--gate-id", default=None)
    args = parser.parse_args()

    if args.create_baseline_from:
        if not args.baseline_id or not args.output:
            parser.error("创建基线需要 --baseline-id 和 --output")
        source_report = _load_model(args.create_baseline_from, EvaluationRunReport)
        baseline = create_regression_baseline(
            report=source_report,
            baseline_id=args.baseline_id,
            scope=RegressionBaselineScope(args.scope),
            notes=args.notes,
        )
        policy = _load_model(args.policy, RegressionGatePolicy)
        verification = compare_evaluation_reports(
            baseline=baseline,
            candidate=source_report,
            policy=policy,
            gate_id="baseline-promotion-check",
        )
        if not verification.passed:
            reasons = "; ".join(item.message for item in verification.findings)
            raise ValueError(f"源报告不满足基线提升政策：{reasons}")
        path = write_regression_baseline(args.output, baseline)
        print(
            json.dumps(
                {
                    "baseline_id": baseline.baseline_id,
                    "scope": baseline.scope.value,
                    "source_run_id": baseline.report.run_id,
                    "source_report_sha256": baseline.source_report_sha256,
                    "path": str(path.resolve()),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    if not args.baseline:
        parser.error("比较候选报告时需要 --baseline")
    baseline = _load_baseline(args.baseline)
    candidate = _load_model(args.candidate, EvaluationRunReport)
    policy = _load_model(args.policy, RegressionGatePolicy)
    gate_id = args.gate_id or _new_gate_id()
    report = compare_evaluation_reports(
        baseline=baseline,
        candidate=candidate,
        policy=policy,
        gate_id=gate_id,
    )
    output_dir = args.output_dir or PROJECT_ROOT / "outputs" / "regression" / gate_id
    json_path, markdown_path = write_regression_gate_artifacts(
        output_dir=output_dir,
        report=report,
    )
    print(
        json.dumps(
            {
                "gate_id": report.gate_id,
                "status": report.status.value,
                "passed": report.passed,
                "blocking_finding_count": sum(
                    item.severity.value == "error" for item in report.findings
                ),
                "json_report": str(json_path.resolve()),
                "markdown_report": str(markdown_path.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if report.status == RegressionGateStatus.INCOMPARABLE:
        raise SystemExit(2)
    if not report.passed:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print(f"回归门禁执行失败：{error}", file=sys.stderr)
        raise SystemExit(2) from error
