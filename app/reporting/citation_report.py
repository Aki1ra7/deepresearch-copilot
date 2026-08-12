"""Build and validate a deterministic, evidence-linked Markdown report."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.evidence.models import (
    ClaimRecord,
    ClaimStatus,
    ClaimType,
    DataOrigin,
    EvidenceRecord,
    EvidenceSourceType,
)
from app.reporting.evidence_ranker import (
    EvidenceRanking,
    RankedEvidence,
    normalize_source_url,
    rank_and_deduplicate_evidence,
)
from app.quality.models import QualityReportRecord, QualitySeverity
from app.research.models import ResearchPlanDraft
from app.utils.word_converter import convert_md_to_pdf


CITATION_LINK_PATTERN = re.compile(r"\[(\d+)]\(#ref-\1\)")
REFERENCE_PATTERN = re.compile(r'<a id="ref-(\d+)"></a>')
MAX_REPORT_EXCERPT_CHARS = 1_200


@dataclass(frozen=True)
class CitationReportValidation:
    valid: bool
    citation_coverage: float
    eligible_claim_count: int
    cited_claim_count: int
    citation_numbers: tuple[int, ...]
    reference_numbers: tuple[int, ...]
    errors: tuple[str, ...]


@dataclass(frozen=True)
class CitationReportResult:
    markdown: str
    ranking: EvidenceRanking
    validation: CitationReportValidation
    markdown_path: Path | None = None
    manifest_path: Path | None = None
    pdf_path: Path | None = None


CLAIM_SECTION_TITLES = {
    ClaimType.FACT: "可验证事实",
    ClaimType.INFERENCE: "分析与推断",
    ClaimType.RECOMMENDATION: "行动建议",
}

ORIGIN_LABELS = {
    DataOrigin.PUBLIC: "公开数据",
    DataOrigin.INTERNAL: "内部数据",
    DataOrigin.USER_PROVIDED: "用户提供",
    DataOrigin.SYNTHETIC: "仿真数据",
}


def _neutralize_reserved_markers(value: str) -> str:
    """防止来源正文伪造系统保留的引用链接或锚点。"""

    value = re.sub(
        r"\[(\d+)]\(#ref-\d+\)",
        lambda match: f"［{match.group(1)}］",
        value,
    )
    return re.sub(r"<a\s+id=[\"']ref-", "&lt;a id=\"ref-", value, flags=re.I)


def _report_excerpt(value: str) -> str:
    normalized = value.strip()
    if len(normalized) <= MAX_REPORT_EXCERPT_CHARS:
        return normalized
    return (
        normalized[:MAX_REPORT_EXCERPT_CHARS].rstrip()
        + "\n\n……（摘录已截断，完整内容可通过 Evidence API 查看）"
    )


def _citation_suffix(
    claim: ClaimRecord,
    ranking: EvidenceRanking,
) -> tuple[str, tuple[int, ...]]:
    numbers = sorted(
        {
            ranking.evidence_to_citation_number[citation.evidence_id]
            for citation in claim.citations
            if citation.evidence_id in ranking.evidence_to_citation_number
        }
    )
    return " ".join(f"[{number}](#ref-{number})" for number in numbers), tuple(numbers)


def _reference_markdown(item: RankedEvidence) -> list[str]:
    evidence = item.evidence
    number = item.citation_number
    if number is None:
        return []
    source_label = evidence.source_name or evidence.source_type.value
    lines = [
        f'### <a id="ref-{number}"></a>[{number}] '
        f"{_neutralize_reserved_markers(evidence.title)}",
        "",
    ]
    lines.append(
        f"- 来源类型：{evidence.source_type.value}；数据性质："
        f"{ORIGIN_LABELS[evidence.data_origin]}；质量分：{item.quality_score:.4f}"
    )
    lines.append(f"- 来源名称：{source_label}")
    if evidence.source_type == EvidenceSourceType.WEB and evidence.source_url:
        canonical_url = normalize_source_url(evidence.source_url) or str(evidence.source_url)
        lines.append(f"- 原始链接：[{canonical_url}]({canonical_url})")
    if evidence.source_locator:
        lines.append(f"- 来源定位：`{evidence.source_locator}`")
    if evidence.published_at:
        lines.append(f"- 发布日期：{evidence.published_at.date().isoformat()}")
    lines.append(f"- 抓取时间：{evidence.retrieved_at.isoformat()}")
    lines.extend(
        ["", "证据摘录：", "", _neutralize_reserved_markers(_report_excerpt(evidence.excerpt))]
    )
    if evidence.source_type == EvidenceSourceType.DATABASE and evidence.source_query:
        lines.extend(
            [
                "",
                "实际执行 SQL：",
                "",
                "```sql",
                _neutralize_reserved_markers(evidence.source_query.strip()),
                "```",
            ]
        )
    if item.duplicate_evidence_ids:
        lines.extend(
            [
                "",
                "已合并重复 Evidence ID："
                + "、".join(f"`{item_id}`" for item_id in item.duplicate_evidence_ids),
            ]
        )
    return lines


def _validate_report(
    markdown: str,
    claims: list[ClaimRecord],
    claim_numbers: dict[str, tuple[int, ...]],
) -> CitationReportValidation:
    citation_values = [int(value) for value in CITATION_LINK_PATTERN.findall(markdown)]
    reference_values = [int(value) for value in REFERENCE_PATTERN.findall(markdown)]
    citations = set(citation_values)
    references = set(reference_values)
    errors: list[str] = []

    duplicate_references = sorted(
        number for number, count in Counter(reference_values).items() if count > 1
    )
    if duplicate_references:
        errors.append(f"引用定义重复：{duplicate_references}")
    dangling = sorted(citations - references)
    if dangling:
        errors.append(f"正文引用缺少对应证据：{dangling}")
    orphan = sorted(references - citations)
    if orphan:
        errors.append(f"参考资料未被正文引用：{orphan}")

    eligible = [
        claim for claim in claims if claim.status != ClaimStatus.INSUFFICIENT_EVIDENCE
    ]
    cited = [claim for claim in eligible if claim_numbers.get(claim.claim_id)]
    uncovered = [claim.claim_id for claim in eligible if not claim_numbers.get(claim.claim_id)]
    if uncovered:
        errors.append("非证据不足结论缺少引用：" + "、".join(uncovered))
    coverage = len(cited) / len(eligible) if eligible else 1.0

    return CitationReportValidation(
        valid=not errors,
        citation_coverage=round(coverage, 4),
        eligible_claim_count=len(eligible),
        cited_claim_count=len(cited),
        citation_numbers=tuple(sorted(citations)),
        reference_numbers=tuple(sorted(references)),
        errors=tuple(errors),
    )


def build_citation_report(
    *,
    task_id: str,
    query: str,
    plan: ResearchPlanDraft,
    evidence: list[EvidenceRecord],
    claims: list[ClaimRecord],
    quality_report: QualityReportRecord | None = None,
) -> CitationReportResult:
    """Build the authoritative report and fail closed on broken citation links."""

    ranking = rank_and_deduplicate_evidence(evidence, claims)
    origins = sorted({ORIGIN_LABELS[item.data_origin] for item in evidence})
    lines = [
        "# 证据驱动研究报告",
        "",
        f"- 任务 ID：`{task_id}`",
        f"- 用户任务：{_neutralize_reserved_markers(query)}",
        f"- 研究目标：{_neutralize_reserved_markers(plan.objective)}",
        f"- 数据边界：{'、'.join(origins) if origins else '未获取证据'}",
        f"- 原始证据 {len(evidence)} 条，去重后 {len(ranking.items)} 条，合并 {ranking.duplicate_count} 条重复证据",
        "",
        "## 研究计划",
        "",
    ]
    for subquestion in plan.subquestions:
        sources = "、".join(item.value for item in subquestion.source_types)
        lines.append(
            f"- **{_neutralize_reserved_markers(subquestion.question_id)}**："
            f"{_neutralize_reserved_markers(subquestion.question)}（数据源：{sources}）"
        )

    if quality_report is not None:
        metrics = quality_report.metrics
        lines.extend(
            [
                "",
                "## 质量审查",
                "",
                f"- 综合分：**{quality_report.quality_score:.1f}/100**"
                f"（{quality_report.grade.value} 级）",
                f"- 质量门禁：{'通过' if quality_report.passed else '未通过，已降级风险结论'}",
                f"- 引用覆盖率：{metrics.citation_coverage:.1%}",
                f"- 数字证据匹配率：{metrics.numeric_grounding_rate:.1%}",
                f"- 计划来源覆盖率：{metrics.source_coverage:.1%}",
                f"- 平均证据可信度：{metrics.average_evidence_credibility:.3f}",
            ]
        )
        if quality_report.issues:
            lines.extend(["", "已识别问题：", ""])
            for issue in quality_report.issues:
                severity = {
                    QualitySeverity.ERROR: "错误",
                    QualitySeverity.WARNING: "警告",
                    QualitySeverity.INFO: "提示",
                }[issue.severity]
                claim_note = f"（Claim `{issue.claim_id}`）" if issue.claim_id else ""
                lines.append(
                    f"- [{severity}] `{issue.code.value}`{claim_note}："
                    f"{_neutralize_reserved_markers(issue.message)}"
                )

    claim_numbers: dict[str, tuple[int, ...]] = {}
    for claim_type, section_title in CLAIM_SECTION_TITLES.items():
        typed_claims = [item for item in claims if item.claim_type == claim_type]
        if not typed_claims:
            continue
        lines.extend(["", f"## {section_title}", ""])
        for claim in typed_claims:
            suffix, numbers = _citation_suffix(claim, ranking)
            claim_numbers[claim.claim_id] = numbers
            citation_text = f" {suffix}" if suffix else ""
            if claim.status == ClaimStatus.INSUFFICIENT_EVIDENCE:
                lines.append(
                    "- **证据不足，暂无法确认：**"
                    f"{_neutralize_reserved_markers(claim.text)}{citation_text}"
                )
            else:
                lines.append(
                    f"- {_neutralize_reserved_markers(claim.text)}{citation_text}"
                )

    lines.extend(["", "## 参考资料", ""])
    if not ranking.cited_items:
        lines.append("当前没有可引用证据。")
    for item in sorted(
        ranking.cited_items,
        key=lambda ranked: ranked.citation_number or 0,
    ):
        lines.extend(_reference_markdown(item))
        lines.append("")

    markdown = "\n".join(lines).rstrip() + "\n"
    validation = _validate_report(markdown, claims, claim_numbers)
    if not validation.valid:
        raise ValueError("引用报告完整性校验失败：" + "；".join(validation.errors))
    return CitationReportResult(
        markdown=markdown,
        ranking=ranking,
        validation=validation,
    )


def _atomic_write_text(path: Path, content: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _manifest_payload(
    *,
    task_id: str,
    result: CitationReportResult,
    quality_report: QualityReportRecord | None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "task_id": task_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "validation": asdict(result.validation),
        "summary": {
            "unique_evidence_count": len(result.ranking.items),
            "cited_evidence_count": len(result.ranking.cited_items),
            "duplicate_evidence_count": result.ranking.duplicate_count,
        },
        "citations": [
            {
                "number": item.citation_number,
                "evidence_id": item.evidence.evidence_id,
                "duplicate_evidence_ids": list(item.duplicate_evidence_ids),
                "source_type": item.evidence.source_type.value,
                "data_origin": item.evidence.data_origin.value,
                "title": item.evidence.title,
                "source_url": normalize_source_url(item.evidence.source_url),
                "quality_score": item.quality_score,
                "quality_components": item.quality_components,
            }
            for item in result.ranking.cited_items
        ],
    }
    if quality_report is not None:
        payload["quality"] = {
            "report_id": quality_report.report_id,
            "report_version": quality_report.report_version,
            "quality_score": quality_report.quality_score,
            "grade": quality_report.grade.value,
            "passed": quality_report.passed,
            "metrics": quality_report.metrics.model_dump(mode="json"),
            "issue_count": len(quality_report.issues),
        }
    return payload


def create_citation_report(
    *,
    session_dir: Path,
    task_id: str,
    query: str,
    plan: ResearchPlanDraft,
    evidence: list[EvidenceRecord],
    claims: list[ClaimRecord],
    quality_report: QualityReportRecord | None = None,
    include_pdf: bool = False,
) -> CitationReportResult:
    """Create Markdown/JSON artifacts and optionally a PDF after validation."""

    result = build_citation_report(
        task_id=task_id,
        query=query,
        plan=plan,
        evidence=evidence,
        claims=claims,
        quality_report=quality_report,
    )
    session_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = session_dir / "citation_report.md"
    manifest_path = session_dir / "citation_report.json"
    _atomic_write_text(markdown_path, result.markdown)
    _atomic_write_text(
        manifest_path,
        json.dumps(
            _manifest_payload(
                task_id=task_id,
                result=result,
                quality_report=quality_report,
            ),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )

    pdf_path: Path | None = None
    if include_pdf:
        candidate = session_dir / "citation_report.pdf"
        conversion_result = convert_md_to_pdf(markdown_path, candidate)
        if not candidate.exists() or candidate.stat().st_size == 0:
            raise RuntimeError(f"PDF 引用报告生成失败：{conversion_result}")
        pdf_path = candidate

    return CitationReportResult(
        markdown=result.markdown,
        ranking=result.ranking,
        validation=result.validation,
        markdown_path=markdown_path,
        manifest_path=manifest_path,
        pdf_path=pdf_path,
    )
