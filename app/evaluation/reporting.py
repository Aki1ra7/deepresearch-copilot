"""M3-2 评测 JSON/Markdown 产物生成。"""

from __future__ import annotations

import json
from pathlib import Path

from app.evaluation.results import EvaluationObservation, EvaluationRunReport


def _percent(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.1%}"


def _number(value: float | None, digits: int = 2) -> str:
    return "N/A" if value is None else f"{value:.{digits}f}"


def render_evaluation_markdown(report: EvaluationRunReport) -> str:
    summary = report.summary
    lines = [
        "# Agent 调研评测报告",
        "",
        f"- 运行 ID：`{report.run_id}`",
        f"- 评测集：`{report.dataset_id}` v{report.dataset_version}",
        f"- 模型：{report.config.provider} / `{report.config.model}`",
        f"- 代码版本：`{report.config.code_version}`",
        f"- 开始时间：{report.started_at.isoformat()}",
        f"- 完成时间：{report.completed_at.isoformat()}",
        "",
        "## 汇总指标",
        "",
        "| 指标 | 结果 | 口径 |",
        "| --- | ---: | --- |",
        f"| 评测任务成功率 | {_percent(summary.task_success_rate)} | 通过评分阈值 / 已执行任务 |",
        f"| 系统完成率 | {_percent(summary.system_completion_rate)} | succeeded / 已执行任务 |",
        f"| 平均总分 | {_number(summary.average_score)} | 已执行任务的 100 分制均值 |",
        f"| 关键事实准确率 | {_percent(summary.average_fact_accuracy)} | 必选事实确定性匹配均值 |",
        f"| 引用覆盖率 | {_percent(summary.average_citation_coverage)} | 非拒答任务 Claim 引用覆盖均值 |",
        f"| 工具选择准确率 | {_percent(summary.tool_selection_accuracy)} | 必需来源齐全且没有使用未允许来源的任务占比 |",
        f"| M3-3 质量审查通过率 | {_percent(summary.quality_review_pass_rate)} | 已采集质量审查的任务中 final_passed 占比 |",
        f"| M3-3 审查覆盖率 | {_percent(summary.quality_review_coverage_rate)} | 有 quality_review.json / 已执行任务 |",
        f"| 平均来源多样性 | {_number(summary.average_source_diversity)} | 每任务实际来源类型数，范围 0～4 |",
        f"| P50 延迟 | {_number(summary.p50_latency_seconds)} 秒 | 已记录任务的端到端耗时 |",
        f"| P95 延迟 | {_number(summary.p95_latency_seconds)} 秒 | 最近秩百分位 |",
        f"| Token 总量 | {summary.total_tokens} | 有 Token 度量的任务合计 |",
        f"| Token 覆盖率 | {_percent(summary.token_coverage_rate)} | 有 Token 度量 / 已执行任务 |",
        f"| 平均估算成本 | {_number(summary.average_estimated_cost, 6)} USD | 仅统计已配置费率的任务 |",
        f"| 成本覆盖率 | {_percent(summary.cost_coverage_rate)} | 有成本估算 / 已执行任务 |",
        "",
        f"已执行 {summary.executed_case_count} 条，通过 {summary.passed_case_count} 条，"
        f"未通过 {summary.failed_case_count} 条，跳过 {summary.skipped_case_count} 条。",
        "",
        "## 用例结果",
        "",
        "| Case | 状态 | 得分 | 阈值 | 通过 | 事实 | 引用 | 来源选择 | 来源数 | 延迟(s) | 成本(USD) |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for result in report.results:
        components = result.component_scores
        lines.append(
            f"| `{result.case_id}` | {result.status.value} | {result.total_score:.2f} | "
            f"{result.pass_score} | {'是' if result.passed else '否'} | "
            f"{components.key_fact_accuracy:.1%} | {components.citation_coverage:.1%} | "
            f"{components.source_selection:.1%} | {result.source_diversity_count} | "
            f"{_number(result.duration_seconds)} | {_number(result.estimated_cost, 6)} |"
        )

    failed = [result for result in report.results if not result.passed]
    if failed:
        lines.extend(["", "## 未通过或跳过原因", ""])
        for result in failed:
            reason = result.skip_reason or result.error_message
            if not reason:
                missed = [
                    fact.fact_id
                    for fact in result.fact_evaluations
                    if fact.required and not fact.matched
                ]
                reason = (
                    "未匹配必选事实：" + "、".join(missed)
                    if missed
                    else "总分未达到阈值"
                )
            lines.append(f"- `{result.case_id}`：{reason}")

    if summary.cost_coverage_rate != 1.0:
        lines.extend(
            [
                "",
                "## 成本说明",
                "",
                "成本未覆盖的任务不会按 0 美元计入平均值。请根据实际供应商账单费率配置 "
                "`DEEPSEEK_INPUT_COST_USD_PER_1M_TOKENS` 和 "
                "`DEEPSEEK_OUTPUT_COST_USD_PER_1M_TOKENS` 后重新运行。",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _atomic_write(path: Path, content: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def write_evaluation_artifacts(
    *,
    output_dir: Path,
    report: EvaluationRunReport,
    observations: list[EvaluationObservation],
) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    observations_path = output_dir / "observations.json"
    report_path = output_dir / "evaluation_report.json"
    markdown_path = output_dir / "evaluation_report.md"
    _atomic_write(
        observations_path,
        json.dumps(
            [item.model_dump(mode="json") for item in observations],
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )
    _atomic_write(
        report_path,
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n",
    )
    _atomic_write(markdown_path, render_evaluation_markdown(report))
    return observations_path, report_path, markdown_path
