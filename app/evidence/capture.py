"""将工具返回值标准化为 Evidence，并归属到当前研究任务。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from app.api.context import get_task_context
from app.evidence.models import (
    DataOrigin,
    EvidenceCreate,
    EvidenceSourceType,
)
from app.evidence.repository import MySQLEvidenceRepository


MAX_EVIDENCE_EXCERPT_CHARS = 10_000
evidence_repository = MySQLEvidenceRepository()


@dataclass(frozen=True)
class EvidenceCaptureReport:
    source_type: EvidenceSourceType
    evidence_ids: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    skipped_reason: str | None = None

    @property
    def recorded_count(self) -> int:
        return len(self.evidence_ids)

    @property
    def status(self) -> str:
        if self.skipped_reason:
            return "skipped"
        if self.evidence_ids and self.warnings:
            return "partial"
        if self.evidence_ids:
            return "recorded"
        return "failed"

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "source_type": self.source_type.value,
            "recorded_count": self.recorded_count,
            "evidence_ids": list(self.evidence_ids),
            "warnings": list(self.warnings),
            "skipped_reason": self.skipped_reason,
        }


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def _json_scalar(value: object) -> str | int | float | bool | None:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def capture_web_search_evidence(
    *,
    query: str,
    topic: str,
    response: dict[str, Any],
    task_id: str | None = None,
    repository: MySQLEvidenceRepository | None = None,
) -> EvidenceCaptureReport:
    """为每个有效 Tavily 结果保存一条网页证据。"""

    active_task_id = task_id or get_task_context()
    if not active_task_id:
        return EvidenceCaptureReport(
            source_type=EvidenceSourceType.WEB,
            skipped_reason="no_task_context",
        )

    active_repository = repository or evidence_repository
    results = response.get("results")
    if not isinstance(results, list):
        return EvidenceCaptureReport(
            source_type=EvidenceSourceType.WEB,
            warnings=("Tavily 响应缺少 results 列表。",),
        )

    evidence_ids: list[str] = []
    warnings: list[str] = []
    for rank, item in enumerate(results, start=1):
        if not isinstance(item, dict):
            warnings.append(f"第 {rank} 条搜索结果不是对象，已跳过。")
            continue

        url = str(item.get("url") or "").strip()
        content = str(item.get("content") or item.get("raw_content") or "").strip()
        if not url or not content:
            warnings.append(f"第 {rank} 条搜索结果缺少 URL 或正文，已跳过。")
            continue

        parsed = urlparse(url)
        source_name = parsed.netloc.casefold() or "公开网页"
        title = str(item.get("title") or source_name).strip()[:500]
        excerpt = content[:MAX_EVIDENCE_EXCERPT_CHARS]
        metadata = {
            "search_query": query,
            "topic": topic,
            "result_rank": rank,
            "tavily_score": _json_scalar(item.get("score")),
            "response_time": _json_scalar(response.get("response_time")),
            "excerpt_truncated": len(content) > len(excerpt),
        }
        try:
            record = active_repository.create_evidence(
                EvidenceCreate(
                    task_id=active_task_id,
                    source_type=EvidenceSourceType.WEB,
                    data_origin=DataOrigin.PUBLIC,
                    title=title,
                    excerpt=excerpt,
                    source_name=source_name,
                    source_url=url,
                    source_locator=f"tavily:result:{rank}",
                    source_query=query,
                    published_at=_parse_datetime(item.get("published_date")),
                    credibility_score=0.5,
                    metadata=metadata,
                )
            )
            evidence_ids.append(record.evidence_id)
        except Exception as error:
            warnings.append(
                f"第 {rank} 条网页证据写入失败：{type(error).__name__}: {error}"
            )

    return EvidenceCaptureReport(
        source_type=EvidenceSourceType.WEB,
        evidence_ids=tuple(evidence_ids),
        warnings=tuple(warnings),
    )


def get_sql_evidence_origin() -> DataOrigin:
    """读取 SQL 数据性质；机器人 Demo 默认按仿真数据保守标记。"""

    raw_value = os.getenv("SQL_EVIDENCE_DATA_ORIGIN", DataOrigin.SYNTHETIC.value)
    try:
        return DataOrigin(raw_value.strip().casefold())
    except ValueError as error:
        allowed = ", ".join(item.value for item in DataOrigin)
        raise ValueError(
            f"SQL_EVIDENCE_DATA_ORIGIN 必须是以下值之一：{allowed}"
        ) from error


def capture_database_evidence(
    *,
    tool_name: str,
    requested_query: str,
    actual_query: str,
    result_text: str,
    referenced_tables: tuple[str, ...],
    statement_type: str,
    returned_rows: int,
    row_truncated: bool,
    output_truncated: bool,
    limit_rewritten: bool,
    task_id: str | None = None,
    repository: MySQLEvidenceRepository | None = None,
) -> EvidenceCaptureReport:
    """将一次成功的只读 SQL 查询保存为数据库证据。"""

    active_task_id = task_id or get_task_context()
    if not active_task_id:
        return EvidenceCaptureReport(
            source_type=EvidenceSourceType.DATABASE,
            skipped_reason="no_task_context",
        )

    active_repository = repository or evidence_repository
    database_name = os.getenv("MYSQL_DATABASE", "deepsearch_db")
    table_label = ", ".join(referenced_tables) if referenced_tables else "schema"
    excerpt = result_text[:MAX_EVIDENCE_EXCERPT_CHARS]
    try:
        record = active_repository.create_evidence(
            EvidenceCreate(
                task_id=active_task_id,
                source_type=EvidenceSourceType.DATABASE,
                data_origin=get_sql_evidence_origin(),
                title=f"{tool_name}：{table_label}"[:500],
                excerpt=excerpt,
                source_name=f"MySQL:{database_name}",
                source_locator=f"{database_name}.{table_label}"[:700],
                source_query=actual_query,
                credibility_score=0.8,
                metadata={
                    "tool_name": tool_name,
                    "requested_query": requested_query,
                    "statement_type": statement_type,
                    "referenced_tables": list(referenced_tables),
                    "returned_rows": returned_rows,
                    "row_truncated": row_truncated,
                    "output_truncated": output_truncated,
                    "limit_rewritten": limit_rewritten,
                    "result_format": "csv",
                    "excerpt_truncated": len(result_text) > len(excerpt),
                },
            )
        )
    except Exception as error:
        return EvidenceCaptureReport(
            source_type=EvidenceSourceType.DATABASE,
            warnings=(f"数据库证据写入失败：{type(error).__name__}: {error}",),
        )

    return EvidenceCaptureReport(
        source_type=EvidenceSourceType.DATABASE,
        evidence_ids=(record.evidence_id,),
    )
