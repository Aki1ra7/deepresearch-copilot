"""M3-3 审查与补检索记录的原子化 JSON 产物。"""

from __future__ import annotations

import json
from pathlib import Path

from app.quality.review_models import QualityReviewArtifact


def write_quality_review_artifact(
    session_dir: Path,
    artifact: QualityReviewArtifact,
) -> Path:
    session_dir.mkdir(parents=True, exist_ok=True)
    target = session_dir / "quality_review.json"
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(artifact.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target
