"""Machine-readable quality artifact writer."""

from __future__ import annotations

import json
from pathlib import Path

from app.quality.models import QualityReportRecord


def write_quality_artifact(
    session_dir: Path,
    report: QualityReportRecord,
) -> Path:
    session_dir.mkdir(parents=True, exist_ok=True)
    path = session_dir / "quality_report.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return path
