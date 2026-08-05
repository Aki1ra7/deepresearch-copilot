"""在主 Agent 执行前生成并校验结构化研究计划。"""

from __future__ import annotations

import json

from app.agent.llm import get_model
from app.evidence.models import EvidenceSourceType
from app.research.models import GeneratedResearchPlan, ResearchPlanDraft
from app.research.structured import invoke_structured_with_retry


PLAN_SYSTEM_PROMPT = """你是企业研究任务规划器。你只输出合法 JSON，不执行研究、
不虚构已经获得的证据。计划必须可执行、来源边界清晰，并把一个复杂任务拆分成
少量互不重复的子问题。数据库查询词应描述指标和口径，网页查询词应适合搜索引擎。"""


def _validate_available_sources(
    plan: ResearchPlanDraft,
    available_sources: frozenset[EvidenceSourceType],
) -> None:
    unavailable = plan.requested_source_types - available_sources
    if unavailable:
        names = ", ".join(sorted(item.value for item in unavailable))
        raise ValueError(f"计划使用了当前不可用的数据源：{names}")


async def generate_research_plan(
    *,
    query: str,
    available_sources: frozenset[EvidenceSourceType],
    model: object | None = None,
    max_attempts: int = 2,
) -> GeneratedResearchPlan:
    if not available_sources:
        raise ValueError("至少需要一个可用研究数据源")

    source_names = ", ".join(sorted(item.value for item in available_sources))
    schema_json = json.dumps(
        ResearchPlanDraft.model_json_schema(),
        ensure_ascii=False,
    )
    prompt = f"""请为下面的用户任务生成结构化研究计划。

用户任务：
{query}

当前可用数据源（只能从中选择）：{source_names}

要求：
1. 生成 1 到 6 个互不重复的子问题，每个子问题至少指定一个数据源和一个检索词。
2. expected_evidence 必须说明期望获得什么可验证事实或指标。
3. constraints 必须包含数据性质、统计口径、事实与推断分离等任务约束。
4. 不要声称已经完成搜索，不要生成不存在的 Evidence ID。
5. 只输出符合下列 JSON Schema 的 JSON 对象，不要 Markdown 代码块：
{schema_json}
"""
    active_model = model or get_model()
    plan, attempts = await invoke_structured_with_retry(
        model=active_model,
        schema=ResearchPlanDraft,
        system_prompt=PLAN_SYSTEM_PROMPT,
        user_prompt=prompt,
        max_attempts=max_attempts,
        validator=lambda value: _validate_available_sources(
            value,
            available_sources,
        ),
    )
    return GeneratedResearchPlan(plan=plan, attempts=attempts)


def format_plan_for_agent(plan: ResearchPlanDraft) -> str:
    """将已验证计划注入原始用户任务，不改变数据库中保存的原始 query。"""

    return (
        "\n\n【已验证的结构化研究计划】\n"
        + json.dumps(plan.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n请按照该计划执行；如实际证据不足，可明确说明缺口，不得编造结果。"
    )

