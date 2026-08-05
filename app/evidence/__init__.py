"""结构化证据、结论与引用模型。"""

from app.evidence.models import (
    CitationCreate,
    CitationRecord,
    CitationRelationship,
    ClaimCreate,
    ClaimRecord,
    ClaimStatus,
    ClaimType,
    ClaimWrite,
    DataOrigin,
    EvidenceCreate,
    EvidenceRecord,
    EvidenceSourceType,
)
from app.evidence.capture import (
    EvidenceCaptureReport,
    capture_database_evidence,
    capture_web_search_evidence,
)
from app.evidence.repository import MySQLEvidenceRepository

__all__ = [
    "CitationCreate",
    "CitationRecord",
    "CitationRelationship",
    "ClaimCreate",
    "ClaimRecord",
    "ClaimStatus",
    "ClaimType",
    "ClaimWrite",
    "DataOrigin",
    "EvidenceCreate",
    "EvidenceCaptureReport",
    "EvidenceRecord",
    "EvidenceSourceType",
    "MySQLEvidenceRepository",
    "capture_database_evidence",
    "capture_web_search_evidence",
]
