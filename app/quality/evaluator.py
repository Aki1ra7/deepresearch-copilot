"""Deterministic claim grounding, source-gap, and quality scoring rules."""

from __future__ import annotations

import csv
import re
from decimal import Decimal, InvalidOperation

from app.evidence.models import (
    ClaimRecord,
    ClaimStatus,
    DataOrigin,
    EvidenceRecord,
)
from app.quality.models import (
    ClaimQualityAssessment,
    QualityEvaluation,
    QualityGrade,
    QualityIssue,
    QualityIssueCode,
    QualityMetrics,
    QualitySeverity,
)
from app.research.models import ResearchPlanDraft


DATE_PATTERN = r"(?:19|20)\d{2}(?:[-/.]\d{1,2}){1,2}|(?:19|20)\d{2}年\d{1,2}月(?:\d{1,2}日)?"
NUMBER_PATTERN = (
    r"(?<![A-Za-z0-9_])[-+]?"
    r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*(?:%|％|万|亿)?"
)
NUMERIC_PATTERN = re.compile(f"{DATE_PATTERN}|{NUMBER_PATTERN}")
SYNTHETIC_REALITY_PATTERN = re.compile(
    r"(?:真实|实际)(?:经营|业务|市场|销售|客户|订单)数据"
)
NEGATED_REALITY_PHRASES = (
    "不代表",
    "并非",
    "不是",
    "不属于",
    "不得视为",
    "不得作为",
    "不得直接作为",
    "不能作为",
    "不能直接作为",
    "不可作为",
    "不可直接作为",
)


def extract_numeric_tokens(text: str) -> list[str]:
    """Extract distinct dates, percentages, and quantities in source order."""

    lines = text.splitlines()
    for header_index, line in enumerate(lines[:-1]):
        header = next(csv.reader([line]))
        if len(header) < 2 or not all(
            re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cell.strip())
            for cell in header
        ):
            continue
        values = _extract_plain_numeric_tokens("\n".join(lines[:header_index]))
        for row in csv.reader(lines[header_index + 1 :]):
            for cell in row:
                values.extend(_extract_plain_numeric_tokens(cell))
        return list(dict.fromkeys(values))
    return _extract_plain_numeric_tokens(text)


def _extract_plain_numeric_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for match in NUMERIC_PATTERN.finditer(text):
        token = re.sub(r"\s+", "", match.group(0))
        if token not in seen:
            tokens.append(token)
            seen.add(token)
    return tokens


def _decimal_text(value: Decimal) -> str:
    normalized = format(value.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return "0" if normalized in {"", "-0"} else normalized


def _date_variant(token: str) -> str | None:
    matched = re.fullmatch(
        r"((?:19|20)\d{2})(?:[-/.年])(\d{1,2})(?:(?:[-/.月])(\d{1,2})日?)?",
        token,
    )
    if not matched:
        return None
    year, month, day = matched.groups()
    if day is None:
        return f"{year}-{int(month):02d}"
    return f"{year}-{int(month):02d}-{int(day):02d}"


def _numeric_variants(token: str) -> set[str]:
    compact = token.replace(" ", "").replace("，", ",")
    date = _date_variant(compact)
    if date:
        return {date}

    unit = ""
    if compact and compact[-1] in {"%", "％", "万", "亿"}:
        unit = compact[-1]
        compact = compact[:-1]
    try:
        value = Decimal(compact.replace(",", ""))
    except InvalidOperation:
        return {token.casefold()}

    variants = {_decimal_text(value)}
    if unit in {"%", "％"}:
        variants.add(_decimal_text(value / Decimal(100)))
    elif unit == "万":
        variants.add(_decimal_text(value * Decimal(10_000)))
    elif unit == "亿":
        variants.add(_decimal_text(value * Decimal(100_000_000)))
    return variants


def _token_is_grounded(token: str, evidence_tokens: list[str]) -> bool:
    claim_variants = _numeric_variants(token)
    return any(
        claim_variants & _numeric_variants(evidence_token)
        for evidence_token in evidence_tokens
    )


def _misrepresents_synthetic_data(text: str) -> bool:
    for match in SYNTHETIC_REALITY_PATTERN.finditer(text):
        prefix = text[max(0, match.start() - 12) : match.start()]
        if not any(phrase in prefix for phrase in NEGATED_REALITY_PHRASES):
            return True
    return False


def _grade(score: float) -> QualityGrade:
    if score >= 90:
        return QualityGrade.A
    if score >= 80:
        return QualityGrade.B
    if score >= 70:
        return QualityGrade.C
    return QualityGrade.D


def _round_rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 1.0


def evaluate_research_quality(
    *,
    plan: ResearchPlanDraft,
    evidence: list[EvidenceRecord],
    claims: list[ClaimRecord],
) -> QualityEvaluation:
    """Evaluate generated claims without another model call."""

    evidence_by_id = {item.evidence_id: item for item in evidence}
    requested_sources = sorted(plan.requested_source_types, key=lambda item: item.value)
    captured_sources = sorted(
        {item.source_type for item in evidence},
        key=lambda item: item.value,
    )
    missing_sources = sorted(
        set(requested_sources) - set(captured_sources),
        key=lambda item: item.value,
    )
    issues: list[QualityIssue] = []

    if not evidence:
        issues.append(
            QualityIssue(
                code=QualityIssueCode.NO_EVIDENCE,
                severity=QualitySeverity.ERROR,
                message="任务没有获得任何可验证 Evidence。",
            )
        )
    if missing_sources:
        issues.append(
            QualityIssue(
                code=QualityIssueCode.MISSING_PLANNED_SOURCE,
                severity=QualitySeverity.WARNING,
                message="研究计划中的部分数据源未获得证据。",
                details={"missing_source_types": [item.value for item in missing_sources]},
            )
        )

    assessments: list[ClaimQualityAssessment] = []
    eligible_claim_count = 0
    cited_claim_count = 0
    numeric_token_count = 0
    supported_numeric_token_count = 0
    cited_evidence_ids: set[str] = set()
    origin_transparency = 1.0

    for claim in claims:
        original_status = claim.status
        assessed_status = original_status
        assessed_confidence = float(claim.confidence_score)
        downgrade_reasons: list[QualityIssueCode] = []
        valid_citations = [
            citation
            for citation in claim.citations
            if citation.evidence_id in evidence_by_id
        ]
        cited_evidence_ids.update(item.evidence_id for item in valid_citations)

        if original_status != ClaimStatus.INSUFFICIENT_EVIDENCE:
            eligible_claim_count += 1
            if valid_citations:
                cited_claim_count += 1
            else:
                downgrade_reasons.append(QualityIssueCode.CLAIM_MISSING_CITATION)
                issues.append(
                    QualityIssue(
                        code=QualityIssueCode.CLAIM_MISSING_CITATION,
                        severity=QualitySeverity.ERROR,
                        message="非证据不足 Claim 没有可解析引用。",
                        claim_id=claim.claim_id,
                    )
                )

        claim_tokens = extract_numeric_tokens(claim.text)
        source_tokens = extract_numeric_tokens(
            "\n".join(
                f"{evidence_by_id[item.evidence_id].title}\n"
                f"{evidence_by_id[item.evidence_id].excerpt}"
                for item in valid_citations
            )
        )
        supported_tokens = [
            token for token in claim_tokens if _token_is_grounded(token, source_tokens)
        ]
        unsupported_tokens = [
            token for token in claim_tokens if token not in supported_tokens
        ]
        if original_status != ClaimStatus.INSUFFICIENT_EVIDENCE:
            numeric_token_count += len(claim_tokens)
            supported_numeric_token_count += len(supported_tokens)
            if unsupported_tokens:
                downgrade_reasons.append(QualityIssueCode.UNSUPPORTED_NUMERIC_CLAIM)
                issues.append(
                    QualityIssue(
                        code=QualityIssueCode.UNSUPPORTED_NUMERIC_CLAIM,
                        severity=QualitySeverity.ERROR,
                        message="Claim 包含无法从其引用 Evidence 直接匹配的数字。",
                        claim_id=claim.claim_id,
                        evidence_ids=[item.evidence_id for item in valid_citations],
                        details={"unsupported_numeric_tokens": unsupported_tokens},
                    )
                )

        cited_evidence = [evidence_by_id[item.evidence_id] for item in valid_citations]
        all_synthetic = bool(cited_evidence) and all(
            item.data_origin == DataOrigin.SYNTHETIC for item in cited_evidence
        )
        if all_synthetic and _misrepresents_synthetic_data(claim.text):
            origin_transparency = 0.0
            downgrade_reasons.append(
                QualityIssueCode.SYNTHETIC_DATA_MISREPRESENTATION
            )
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.SYNTHETIC_DATA_MISREPRESENTATION,
                    severity=QualitySeverity.ERROR,
                    message="Claim 将仿真数据表述为真实或实际业务数据。",
                    claim_id=claim.claim_id,
                    evidence_ids=[item.evidence_id for item in valid_citations],
                )
            )

        if downgrade_reasons and original_status != ClaimStatus.INSUFFICIENT_EVIDENCE:
            assessed_status = ClaimStatus.INSUFFICIENT_EVIDENCE
            assessed_confidence = min(assessed_confidence, 0.25)

        assessments.append(
            ClaimQualityAssessment(
                claim_id=claim.claim_id,
                original_status=original_status,
                assessed_status=assessed_status,
                original_confidence_score=claim.confidence_score,
                assessed_confidence_score=assessed_confidence,
                citation_count=len(valid_citations),
                numeric_tokens=claim_tokens,
                supported_numeric_tokens=supported_tokens,
                unsupported_numeric_tokens=unsupported_tokens,
                downgrade_reasons=list(dict.fromkeys(downgrade_reasons)),
            )
        )

    credibility_values = [
        float(evidence_by_id[evidence_id].credibility_score)
        for evidence_id in sorted(cited_evidence_ids)
    ]
    average_credibility = (
        round(sum(credibility_values) / len(credibility_values), 4)
        if credibility_values
        else 0.0
    )
    if credibility_values and average_credibility < 0.5:
        issues.append(
            QualityIssue(
                code=QualityIssueCode.LOW_CREDIBILITY_EVIDENCE,
                severity=QualitySeverity.WARNING,
                message="已引用 Evidence 的平均可信度低于 0.5。",
                evidence_ids=sorted(cited_evidence_ids),
                details={"average_evidence_credibility": average_credibility},
            )
        )

    citation_coverage = _round_rate(cited_claim_count, eligible_claim_count)
    numeric_grounding = _round_rate(
        supported_numeric_token_count,
        numeric_token_count,
    )
    source_coverage = _round_rate(
        len(set(requested_sources) & set(captured_sources)),
        len(requested_sources),
    )
    metrics = QualityMetrics(
        citation_coverage=citation_coverage,
        numeric_grounding_rate=numeric_grounding,
        source_coverage=source_coverage,
        average_evidence_credibility=average_credibility,
        origin_transparency=origin_transparency,
        eligible_claim_count=eligible_claim_count,
        cited_claim_count=cited_claim_count,
        numeric_token_count=numeric_token_count,
        supported_numeric_token_count=supported_numeric_token_count,
        requested_source_types=requested_sources,
        captured_source_types=captured_sources,
        missing_source_types=missing_sources,
    )
    score = round(
        100
        * (
            citation_coverage * 0.30
            + numeric_grounding * 0.30
            + source_coverage * 0.20
            + average_credibility * 0.15
            + origin_transparency * 0.05
        ),
        1,
    )
    has_error = any(item.severity == QualitySeverity.ERROR for item in issues)
    return QualityEvaluation(
        quality_score=score,
        grade=_grade(score),
        passed=score >= 70 and not has_error,
        metrics=metrics,
        issues=issues,
        claim_assessments=assessments,
    )


def build_claim_quality_updates(
    evaluation: QualityEvaluation,
) -> list[tuple[str, ClaimStatus, float]]:
    return [
        (
            item.claim_id,
            item.assessed_status,
            item.assessed_confidence_score,
        )
        for item in evaluation.claim_assessments
        if item.assessed_status != item.original_status
        or item.assessed_confidence_score != item.original_confidence_score
    ]
