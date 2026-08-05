"""基于最终回答和任务 Evidence 生成可验证 Claim。"""

from __future__ import annotations

import json

from app.agent.llm import get_model
from app.evidence.models import (
    CitationCreate,
    ClaimCreate,
    ClaimStatus,
    ClaimType,
    ClaimWrite,
    EvidenceRecord,
)
from app.research.models import (
    GeneratedClaimBatch,
    GeneratedClaimDraft,
    GeneratedClaims,
)
from app.research.structured import invoke_structured_with_retry


MAX_SYNTHESIS_EVIDENCE = 20
MAX_SYNTHESIS_EXCERPT_CHARS = 1_200

CLAIM_SYSTEM_PROMPT = """你是研究结论审查器。你只能基于提供的 Evidence 和最终回答
提取结论，只输出合法 JSON。必须区分 fact、inference、recommendation，不得创造
Evidence ID，不得把 synthetic 数据描述成真实经营数据。引用关系必须反映证据究竟是
直接支持、反驳还是只提供背景。"""


def _evidence_packet(evidence: list[EvidenceRecord]) -> list[dict[str, object]]:
    return [
        {
            "evidence_id": item.evidence_id,
            "source_type": item.source_type.value,
            "data_origin": item.data_origin.value,
            "title": item.title,
            "excerpt": item.excerpt[:MAX_SYNTHESIS_EXCERPT_CHARS],
            "source_url": str(item.source_url) if item.source_url else None,
            "source_query": item.source_query,
        }
        for item in evidence[:MAX_SYNTHESIS_EVIDENCE]
    ]


def _validate_claim_evidence_ids(
    batch: GeneratedClaimBatch,
    allowed_ids: frozenset[str],
) -> None:
    referenced_ids = {
        citation.evidence_id
        for claim in batch.claims
        for citation in claim.citations
    }
    unknown_ids = referenced_ids - allowed_ids
    if unknown_ids:
        raise ValueError(
            "Claim 引用了不存在的 Evidence ID："
            + ", ".join(sorted(unknown_ids))
        )
    for claim in batch.claims:
        if claim.status != ClaimStatus.INSUFFICIENT_EVIDENCE and not claim.citations:
            raise ValueError("非 insufficient_evidence 结论必须至少引用一条证据")


def _insufficient_evidence_batch() -> GeneratedClaimBatch:
    return GeneratedClaimBatch(
        claims=[
            GeneratedClaimDraft(
                claim_type=ClaimType.INFERENCE,
                text="当前任务没有获得可验证证据，无法形成确定性研究结论。",
                status=ClaimStatus.INSUFFICIENT_EVIDENCE,
                confidence_score=0,
                reasoning="工具层未持久化任何 Evidence，应补充数据源后重新研究。",
                citations=[],
            )
        ]
    )


async def generate_claims(
    *,
    query: str,
    final_result: str | None,
    evidence: list[EvidenceRecord],
    model: object | None = None,
    max_attempts: int = 2,
) -> GeneratedClaims:
    if not evidence:
        return GeneratedClaims(batch=_insufficient_evidence_batch(), attempts=0)

    packet = _evidence_packet(evidence)
    allowed_ids = frozenset(item["evidence_id"] for item in packet)
    schema_json = json.dumps(
        GeneratedClaimBatch.model_json_schema(),
        ensure_ascii=False,
    )
    prompt = f"""请从本次研究结果中提取 1 到 12 条关键结论。

用户原始任务：
{query}

Agent 最终回答：
{final_result or "（最终回答为空）"}

允许引用的 Evidence（不得引用列表外 ID）：
{json.dumps(packet, ensure_ascii=False)}

要求：
1. 可直接验证的内容标为 fact；分析判断标为 inference；行动建议标为 recommendation。
2. supported 结论至少包含一条 relationship=supports 的引用。
3. 证据不足的内容标为 insufficient_evidence，不要伪造引用。
4. synthetic 证据只能支撑演示数据事实或演示性推断，不能写成真实市场事实。
5. 只输出符合下列 JSON Schema 的 JSON 对象，不要 Markdown 代码块：
{schema_json}
"""
    active_model = model or get_model()
    batch, attempts = await invoke_structured_with_retry(
        model=active_model,
        schema=GeneratedClaimBatch,
        system_prompt=CLAIM_SYSTEM_PROMPT,
        user_prompt=prompt,
        max_attempts=max_attempts,
        validator=lambda value: _validate_claim_evidence_ids(value, allowed_ids),
    )
    return GeneratedClaims(batch=batch, attempts=attempts)


def build_claim_writes(task_id: str, generated: GeneratedClaims) -> list[ClaimWrite]:
    """为 LLM 生成内容分配服务端 ID，并转换为原子持久化输入。"""

    return [
        ClaimWrite(
            claim=ClaimCreate(
                task_id=task_id,
                claim_type=item.claim_type,
                text=item.text,
                status=item.status,
                confidence_score=item.confidence_score,
                reasoning=item.reasoning,
            ),
            citations=[
                CitationCreate(
                    evidence_id=citation.evidence_id,
                    relationship=citation.relationship,
                    relevance_score=citation.relevance_score,
                    notes=citation.notes,
                )
                for citation in item.citations
            ],
        )
        for item in generated.batch.claims
    ]

