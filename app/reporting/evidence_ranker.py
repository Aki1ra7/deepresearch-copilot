"""Deterministic evidence normalization, de-duplication, and ranking."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.evidence.models import ClaimRecord, EvidenceRecord, EvidenceSourceType


TRACKING_QUERY_KEYS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "ref_src",
        "spm",
    }
)


@dataclass(frozen=True)
class RankedEvidence:
    """One canonical evidence item and the duplicate records merged into it."""

    evidence: EvidenceRecord
    quality_score: float
    quality_components: dict[str, float]
    duplicate_evidence_ids: tuple[str, ...]
    citation_number: int | None


@dataclass(frozen=True)
class EvidenceRanking:
    items: tuple[RankedEvidence, ...]
    evidence_to_canonical: dict[str, str]
    evidence_to_citation_number: dict[str, int]

    @property
    def duplicate_count(self) -> int:
        return sum(len(item.duplicate_evidence_ids) for item in self.items)

    @property
    def cited_items(self) -> tuple[RankedEvidence, ...]:
        return tuple(item for item in self.items if item.citation_number is not None)


def normalize_source_url(url: object | None) -> str | None:
    """Return a canonical URL while preserving business-relevant query parameters."""

    if url is None:
        return None
    raw = str(url).strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    scheme = parsed.scheme.casefold()
    hostname = (parsed.hostname or "").casefold()
    if not scheme or not hostname:
        return raw

    port = parsed.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{hostname}:{port}"
    else:
        host = hostname

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query_items = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_")
        and key.casefold() not in TRACKING_QUERY_KEYS
    ]
    query = urlencode(sorted(query_items, key=lambda item: (item[0], item[1])))
    return urlunsplit((scheme, host, path, query, ""))


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[^\w]+", "", value.casefold(), flags=re.UNICODE)


def _normalized_sql(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def _web_content_key(item: EvidenceRecord) -> str:
    return _normalize_text(f"{item.title}\n{item.excerpt}")[:4_000]


def _is_duplicate(left: EvidenceRecord, right: EvidenceRecord) -> bool:
    if left.source_type != right.source_type:
        return False

    if left.source_type == EvidenceSourceType.WEB:
        left_url = normalize_source_url(left.source_url)
        right_url = normalize_source_url(right.source_url)
        if left_url and left_url == right_url:
            return True
        left_content = _web_content_key(left)
        right_content = _web_content_key(right)
        if left_content and left_content == right_content:
            return True
        return (
            min(len(left_content), len(right_content)) >= 120
            and SequenceMatcher(None, left_content, right_content).ratio() >= 0.94
        )

    if left.source_type == EvidenceSourceType.DATABASE:
        return bool(
            _normalized_sql(left.source_query)
            and _normalized_sql(left.source_query) == _normalized_sql(right.source_query)
            and _normalize_text(left.excerpt) == _normalize_text(right.excerpt)
        )

    left_locator = _normalize_text(left.source_locator)
    right_locator = _normalize_text(right.source_locator)
    left_content = _web_content_key(left)
    right_content = _web_content_key(right)
    if left_locator and left_locator == right_locator and left_content == right_content:
        return True
    return bool(left_content and left_content == right_content)


def _recency_score(item: EvidenceRecord, now: datetime) -> float:
    if item.published_at is None:
        return 0.5
    published_at = item.published_at
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=timezone.utc)
    age_days = max((now - published_at.astimezone(timezone.utc)).days, 0)
    if age_days <= 365:
        return 1.0
    if age_days <= 1_095:
        return 0.7
    return 0.4


def _source_completeness(item: EvidenceRecord) -> float:
    if item.source_type == EvidenceSourceType.WEB:
        fields = (item.source_url, item.source_name, item.published_at)
    elif item.source_type == EvidenceSourceType.DATABASE:
        fields = (item.source_query, item.source_locator, item.metadata)
    else:
        fields = (item.source_locator, item.source_name, item.metadata)
    return sum(bool(value) for value in fields) / len(fields)


def _quality_components(
    item: EvidenceRecord,
    *,
    max_relevance: dict[str, float],
    citation_counts: Counter[str],
    now: datetime,
) -> dict[str, float]:
    return {
        "credibility": float(item.credibility_score),
        "citation_relevance": max_relevance.get(item.evidence_id, 0.0),
        "source_completeness": _source_completeness(item),
        "citation_frequency": min(citation_counts[item.evidence_id] / 3, 1.0),
        "recency": _recency_score(item, now),
    }


def _quality_score(components: dict[str, float]) -> float:
    return round(
        components["credibility"] * 0.45
        + components["citation_relevance"] * 0.25
        + components["source_completeness"] * 0.15
        + components["citation_frequency"] * 0.10
        + components["recency"] * 0.05,
        4,
    )


def rank_and_deduplicate_evidence(
    evidence: list[EvidenceRecord],
    claims: list[ClaimRecord],
    *,
    now: datetime | None = None,
) -> EvidenceRanking:
    """Merge duplicates and assign stable citation numbers to cited groups only."""

    active_now = now or datetime.now(timezone.utc)
    if active_now.tzinfo is None:
        active_now = active_now.replace(tzinfo=timezone.utc)

    citation_counts: Counter[str] = Counter()
    max_relevance: dict[str, float] = defaultdict(float)
    cited_ids: set[str] = set()
    for claim in claims:
        for citation in claim.citations:
            cited_ids.add(citation.evidence_id)
            citation_counts[citation.evidence_id] += 1
            max_relevance[citation.evidence_id] = max(
                max_relevance[citation.evidence_id],
                float(citation.relevance_score),
            )

    components_by_id = {
        item.evidence_id: _quality_components(
            item,
            max_relevance=max_relevance,
            citation_counts=citation_counts,
            now=active_now,
        )
        for item in evidence
    }
    scores = {
        evidence_id: _quality_score(components)
        for evidence_id, components in components_by_id.items()
    }

    parents = list(range(len(evidence)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parents[right_root] = left_root

    for left_index, left in enumerate(evidence):
        for right_index in range(left_index + 1, len(evidence)):
            if _is_duplicate(left, evidence[right_index]):
                union(left_index, right_index)

    grouped: dict[int, list[EvidenceRecord]] = defaultdict(list)
    for index, item in enumerate(evidence):
        grouped[find(index)].append(item)

    group_rows: list[tuple[EvidenceRecord, list[EvidenceRecord], float]] = []
    for group in grouped.values():
        ordered = sorted(
            group,
            key=lambda item: (-scores[item.evidence_id], item.evidence_id),
        )
        canonical = ordered[0]
        group_rows.append((canonical, ordered[1:], scores[canonical.evidence_id]))

    group_rows.sort(
        key=lambda row: (
            -row[2],
            row[0].source_type.value,
            normalize_source_url(row[0].source_url) or "",
            _normalized_sql(row[0].source_query),
            _normalize_text(row[0].title),
            row[0].evidence_id,
        )
    )

    evidence_to_canonical: dict[str, str] = {}
    citation_number_by_canonical: dict[str, int] = {}
    next_number = 1
    for canonical, duplicates, _score in group_rows:
        group_ids = {canonical.evidence_id, *(item.evidence_id for item in duplicates)}
        for evidence_id in group_ids:
            evidence_to_canonical[evidence_id] = canonical.evidence_id
        if group_ids & cited_ids:
            citation_number_by_canonical[canonical.evidence_id] = next_number
            next_number += 1

    evidence_to_citation_number = {
        evidence_id: citation_number_by_canonical[canonical_id]
        for evidence_id, canonical_id in evidence_to_canonical.items()
        if canonical_id in citation_number_by_canonical
    }
    items = tuple(
        RankedEvidence(
            evidence=canonical,
            quality_score=score,
            quality_components=components_by_id[canonical.evidence_id],
            duplicate_evidence_ids=tuple(item.evidence_id for item in duplicates),
            citation_number=citation_number_by_canonical.get(canonical.evidence_id),
        )
        for canonical, duplicates, score in group_rows
    )
    return EvidenceRanking(
        items=items,
        evidence_to_canonical=evidence_to_canonical,
        evidence_to_citation_number=evidence_to_citation_number,
    )
