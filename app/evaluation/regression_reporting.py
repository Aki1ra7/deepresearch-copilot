"""M3-4 基线与回归门禁的 JSON / Markdown 产物。"""

from __future__ import annotations

import json
from pathlib import Path

from app.evaluation.regression_models import (
    RegressionBaselineArtifact,
    RegressionGateReport,
)


def _number(value: float | None, digits: int = 4) -> str:
    return "N/A" if value is None else f"{value:.{digits}f}"


def _percent(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.1%}"


def render_regression_markdown(report: RegressionGateReport) -> str:
    lines = [
        "# Agent 评测回归门禁",
        "",
        f"- 门禁 ID：`{report.gate_id}`",
        f"- 基线：`{report.baseline_id}` / `{report.baseline_run_id}`",
        f"- 候选运行：`{report.candidate_run_id}`",
        f"- 政策：`{report.policy.policy_id}`",
        f"- 状态：**{report.status.value}**",
        f"- 是否可比：{'yes' if report.comparable else 'no'}",
        f"- 门禁通过：{'yes' if report.passed else 'no'}",
        "",
    ]
    if report.metric_results:
        lines.extend(
            [
                "## 指标差异",
                "",
                "| 指标 | 方向 | 基线 | 候选 | 差值 | 相对变化 | 结果 |",
                "| --- | --- | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for item in report.metric_results:
            lines.append(
                f"| `{item.metric}` | {item.direction.value} | "
                f"{_number(item.baseline_value)} | {_number(item.candidate_value)} | "
                f"{_number(item.absolute_delta)} | {_percent(item.relative_change)} | "
                f"{'pass' if item.passed else 'fail'}"
                f"{' / N/A' if not item.evaluated else ''} |"
            )

    failed_cases = [item for item in report.case_results if not item.passed]
    if failed_cases:
        lines.extend(
            [
                "",
                "## 用例退化",
                "",
                "| Case | 基线分 | 候选分 | 差值 | 基线通过 | 候选通过 | 原因 |",
                "| --- | ---: | ---: | ---: | --- | --- | --- |",
            ]
        )
        for item in failed_cases:
            lines.append(
                f"| `{item.case_id}` | {item.baseline_score:.2f} | "
                f"{item.candidate_score:.2f} | {item.score_delta:.2f} | "
                f"{'yes' if item.baseline_passed else 'no'} | "
                f"{'yes' if item.candidate_passed else 'no'} | "
                f"{', '.join(item.reasons)} |"
            )

    if report.findings:
        lines.extend(["", "## 门禁发现", ""])
        for finding in report.findings:
            location = finding.case_id or finding.metric
            suffix = f" (`{location}`)" if location else ""
            lines.append(
                f"- [{finding.severity.value}] `{finding.code}`{suffix}："
                f"{finding.message}"
            )
    else:
        lines.extend(["", "## 结论", "", "未发现超过政策阈值的退化。"])
    return "\n".join(lines).rstrip() + "\n"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def write_regression_baseline(
    path: Path,
    baseline: RegressionBaselineArtifact,
) -> Path:
    _atomic_write(
        path,
        json.dumps(baseline.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n",
    )
    return path


def write_regression_gate_artifacts(
    *,
    output_dir: Path,
    report: RegressionGateReport,
) -> tuple[Path, Path]:
    json_path = output_dir / "regression_report.json"
    markdown_path = output_dir / "regression_report.md"
    _atomic_write(
        json_path,
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n",
    )
    _atomic_write(markdown_path, render_regression_markdown(report))
    return json_path, markdown_path
