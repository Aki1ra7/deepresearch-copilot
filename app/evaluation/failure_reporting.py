"""M3-5 真实失败案例集的可读 Markdown 复盘报告。"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from app.evaluation.failure_cases import FailureCaseDataset


def _table_text(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def render_failure_case_markdown(dataset: FailureCaseDataset) -> str:
    status_counts = Counter(item.status.value for item in dataset.cases)
    category_counts = Counter(item.category.value for item in dataset.cases)
    lines = [
        "# M3-5 幻觉、误判与失败案例复盘",
        "",
        f"> 案例集：`{dataset.dataset_id}` v{dataset.version}  ",
        f"> 最后更新：{dataset.updated_on.isoformat()}  ",
        "> 范围：仅收录本项目开发和真实冒烟中已发生的案例",
        "",
        "## 1. 案例集原则",
        "",
        dataset.description,
        "",
        "- 不把模型输出错误、评测器误判、工程运行错误混为同一类问题。",
        "- 已修复或已缓解案例必须对应到仓库中实际存在的回归测试。",
        "- 未解决风险保持 `open`，不通过文档描述伪造“已修复”。",
        "- 原始历史产物保留当时判定，不事后篡改分数或状态。",
        "",
        "## 2. 汇总",
        "",
        f"- 案例总数：{len(dataset.cases)}",
        f"- 状态：{dict(sorted(status_counts.items()))}",
        f"- 类别：{dict(sorted(category_counts.items()))}",
        "",
        "| ID | 标题 | 类别 | 严重级别 | 状态 | 发生日期 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case in dataset.cases:
        lines.append(
            f"| `{case.case_id}` | {_table_text(case.title)} | "
            f"{case.category.value} | {case.severity.value} | {case.status.value} | "
            f"{case.occurred_on.isoformat()} |"
        )

    lines.extend(["", "## 3. 详细复盘", ""])
    for case in dataset.cases:
        lines.extend(
            [
                f"### {case.case_id} {case.title}",
                "",
                f"- 类别 / 严重级别：`{case.category.value}` / `{case.severity.value}`",
                f"- 状态：`{case.status.value}`",
                f"- 发生 / 解决：{case.occurred_on.isoformat()} / "
                f"{case.resolved_on.isoformat() if case.resolved_on else 'N/A'}",
                "",
                f"**现象**：{case.symptom}",
                "",
                f"**期望**：{case.expected_behavior}",
                "",
                f"**实际**：{case.actual_behavior}",
                "",
                f"**根因**：{case.root_cause}",
                "",
                f"**影响**：{case.impact}",
                "",
                f"**发现方式**：{case.detection}",
                "",
            ]
        )
        if case.resolution:
            lines.extend([f"**修复/缓解**：{case.resolution}", ""])
        if case.remediation_plan:
            lines.extend([f"**后续计划**：{case.remediation_plan}", ""])
        lines.append("**证据索引**：")
        lines.append("")
        for reference in case.source_references:
            lines.append(
                f"- `{reference.kind.value}` `{reference.value}`："
                f"{reference.description}"
            )
        if case.observed_metrics:
            lines.extend(["", "**实测数据**："])
            lines.append("")
            for name, value in sorted(case.observed_metrics.items()):
                lines.append(f"- `{name}` = {value}")
        if case.prevention_tests:
            lines.extend(["", "**防回归测试**："])
            lines.append("")
            lines.extend(f"- `{item}`" for item in case.prevention_tests)
        if case.verification_commands:
            lines.extend(["", "**验证命令**："])
            lines.append("")
            lines.extend(f"- `{item}`" for item in case.verification_commands)
        lines.extend(["", "**经验**：", ""])
        lines.extend(f"- {item}" for item in case.lessons)
        lines.append("")

    lines.extend(
        [
            "## 4. 跨案例结论",
            "",
            "1. 错误不只来自模型；评测规则、编码环境和任务编排也会制造假失败或实际故障。",
            "2. 确定性规则和 LLM Judge 应互相校验，但不能无审计地相互覆盖。",
            "3. 数据边界、统计口径和计算公式要进入结构化 Evidence/Claim 和固定评测，不应只写在提示词中。",
            "4. 已修复案例只有在对应测试节点真实存在且全量门禁通过时，才能作为作品集可验证证据。",
            "5. 主 Agent 的全局工具预算仍是 open 风险，应在后续可观测或可靠性阶段优先补齐。",
            "",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def write_failure_case_markdown(
    path: Path,
    dataset: FailureCaseDataset,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(render_failure_case_markdown(dataset), encoding="utf-8")
    temporary.replace(path)
    return path
