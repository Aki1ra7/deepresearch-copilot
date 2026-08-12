"""M2-5 machine-readable quality artifact test."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from app.quality import write_quality_artifact
from app.quality.models import (
    QualityEvaluation,
    QualityGrade,
    QualityMetrics,
    QualityReportRecord,
)


def test_quality_artifact_is_complete_and_utf8(tmp_path) -> None:
    evaluation = QualityEvaluation(
        quality_score=88.5,
        grade=QualityGrade.B,
        passed=True,
        metrics=QualityMetrics(
            citation_coverage=1,
            numeric_grounding_rate=0.8,
            source_coverage=1,
            average_evidence_credibility=0.9,
            origin_transparency=1,
            eligible_claim_count=5,
            cited_claim_count=5,
            numeric_token_count=5,
            supported_numeric_token_count=4,
            requested_source_types=["database"],
            captured_source_types=["database"],
            missing_source_types=[],
        ),
        issues=[],
        claim_assessments=[],
    )
    report = QualityReportRecord(
        report_id="99324f26-3ab0-4659-916a-a7cdfc1ce4ce",
        task_id="task-quality",
        report_version=1,
        created_at=datetime.now(timezone.utc),
        **evaluation.model_dump(),
    )

    path = write_quality_artifact(tmp_path, report)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert path.name == "quality_report.json"
    assert payload["quality_score"] == 88.5
    assert payload["metrics"]["supported_numeric_token_count"] == 4
