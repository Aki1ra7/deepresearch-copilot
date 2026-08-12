"""Regenerate M2-4 report artifacts for an existing persisted task."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from app.api.server import _collect_artifacts
from app.evidence import MySQLEvidenceRepository
from app.quality import MySQLQualityRepository
from app.reporting import create_citation_report
from app.research import MySQLResearchRepository
from app.tasking import MySQLTaskRepository


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = REPOSITORY_ROOT / "app"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("task_id")
    parser.add_argument("--pdf", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    load_dotenv(REPOSITORY_ROOT / ".env")
    task_repository = MySQLTaskRepository()
    evidence_repository = MySQLEvidenceRepository()
    research_repository = MySQLResearchRepository()
    quality_repository = MySQLQualityRepository()
    quality_repository.initialize()

    task = task_repository.get_task(args.task_id)
    if task is None:
        raise SystemExit(f"任务不存在：{args.task_id}")
    if not task.output_dir:
        raise SystemExit(f"任务没有输出目录：{args.task_id}")
    plan = research_repository.get_latest_plan(args.task_id)
    if plan is None:
        raise SystemExit(f"任务没有研究计划：{args.task_id}")

    evidence = evidence_repository.list_evidence(args.task_id, limit=200)
    claims = evidence_repository.list_claims(args.task_id, limit=200)
    quality_report = quality_repository.get_latest_report(args.task_id)
    session_dir = (APP_ROOT / task.output_dir).resolve()
    if not session_dir.is_relative_to((APP_ROOT / "output").resolve()):
        raise SystemExit("任务输出目录越界")

    result = create_citation_report(
        session_dir=session_dir,
        task_id=args.task_id,
        query=task.query_text,
        plan=plan.plan,
        evidence=evidence,
        claims=claims,
        quality_report=quality_report,
        include_pdf=args.pdf,
    )
    task_repository.replace_artifacts(
        args.task_id,
        _collect_artifacts(session_dir),
    )
    print(
        json.dumps(
            {
                "task_id": args.task_id,
                "valid": result.validation.valid,
                "citation_coverage": result.validation.citation_coverage,
                "unique_evidence_count": len(result.ranking.items),
                "duplicate_evidence_count": result.ranking.duplicate_count,
                "markdown_path": str(result.markdown_path),
                "pdf_path": str(result.pdf_path) if result.pdf_path else None,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
