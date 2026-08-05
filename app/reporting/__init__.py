"""M2-4 证据去重、质量排序与引用报告。"""

from app.reporting.citation_report import (
    CitationReportResult,
    CitationReportValidation,
    build_citation_report,
    create_citation_report,
)
from app.reporting.evidence_ranker import (
    EvidenceRanking,
    RankedEvidence,
    normalize_source_url,
    rank_and_deduplicate_evidence,
)

__all__ = [
    "CitationReportResult",
    "CitationReportValidation",
    "EvidenceRanking",
    "RankedEvidence",
    "build_citation_report",
    "create_citation_report",
    "normalize_source_url",
    "rank_and_deduplicate_evidence",
]
