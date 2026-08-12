"""Versioned MySQL persistence for M2-5 quality reports."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from typing import Iterator

from mysql.connector import Error, connect
from mysql.connector.abstracts import MySQLConnectionAbstract

from app.quality.models import QualityEvaluation, QualityGrade, QualityReportRecord
from app.storage import get_db_config


CREATE_QUALITY_REPORTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS research_quality_reports (
    report_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    report_version INT UNSIGNED NOT NULL,
    quality_score DECIMAL(5,2) NOT NULL,
    quality_grade CHAR(1) NOT NULL,
    passed BOOLEAN NOT NULL,
    report_json JSON NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_quality_report_task_version (task_id, report_version),
    INDEX idx_quality_report_task_created (task_id, created_at DESC),
    CONSTRAINT fk_quality_report_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_quality_report_score CHECK (
        quality_score >= 0 AND quality_score <= 100
    ),
    CONSTRAINT chk_quality_report_grade CHECK (
        quality_grade IN ('A', 'B', 'C', 'D')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


class QualityRepositoryError(RuntimeError):
    """Quality report schema or persistence is unavailable."""


def _json_object(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        loaded = json.loads(value)
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _as_record(row: dict) -> QualityReportRecord:
    evaluation = QualityEvaluation.model_validate(_json_object(row["report_json"]))
    return QualityReportRecord(
        report_id=row["report_id"],
        task_id=row["task_id"],
        report_version=int(row["report_version"]),
        quality_score=float(row["quality_score"]),
        grade=QualityGrade(row["quality_grade"]),
        passed=bool(row["passed"]),
        metrics=evaluation.metrics,
        issues=evaluation.issues,
        claim_assessments=evaluation.claim_assessments,
        created_at=row["created_at"],
    )


class MySQLQualityRepository:
    def __init__(self, connection_timeout_seconds: int = 3) -> None:
        self.connection_timeout_seconds = connection_timeout_seconds

    def _config(self) -> dict[str, object]:
        config = get_db_config().copy()
        config["autocommit"] = False
        config["connection_timeout"] = self.connection_timeout_seconds
        return config

    @contextmanager
    def _connection(self) -> Iterator[MySQLConnectionAbstract]:
        try:
            with connect(**self._config()) as connection:
                try:
                    yield connection
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
        except Error as error:
            raise QualityRepositoryError(
                f"质量报告数据库操作失败：{getattr(error, 'msg', str(error))}"
            ) from error

    def initialize(self) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(CREATE_QUALITY_REPORTS_TABLE_SQL)

    def create_report(
        self,
        *,
        task_id: str,
        evaluation: QualityEvaluation,
    ) -> QualityReportRecord:
        report_id = str(uuid.uuid4())
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    "SELECT 1 FROM research_tasks WHERE task_id = %s FOR UPDATE",
                    (task_id,),
                )
                if cursor.fetchone() is None:
                    raise QualityRepositoryError(f"研究任务不存在：{task_id}")
                cursor.execute(
                    """
                    SELECT COALESCE(MAX(report_version), 0) + 1 AS next_version
                    FROM research_quality_reports WHERE task_id = %s
                    """,
                    (task_id,),
                )
                version = int(cursor.fetchone()["next_version"])
                cursor.execute(
                    """
                    INSERT INTO research_quality_reports (
                        report_id, task_id, report_version, quality_score,
                        quality_grade, passed, report_json
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        report_id,
                        task_id,
                        version,
                        evaluation.quality_score,
                        evaluation.grade.value,
                        evaluation.passed,
                        json.dumps(evaluation.model_dump(mode="json"), ensure_ascii=False),
                    ),
                )
        record = self.get_latest_report(task_id)
        if record is None:
            raise QualityRepositoryError("质量报告创建后无法读取。")
        return record

    def get_latest_report(self, task_id: str) -> QualityReportRecord | None:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    """
                    SELECT * FROM research_quality_reports
                    WHERE task_id = %s
                    ORDER BY report_version DESC LIMIT 1
                    """,
                    (task_id,),
                )
                row = cursor.fetchone()
        return _as_record(row) if row else None
