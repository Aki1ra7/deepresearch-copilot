"""结构化 ResearchPlan 的 MySQL 持久化。"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Iterator

from mysql.connector import Error, connect
from mysql.connector.abstracts import MySQLConnectionAbstract

from app.research.models import (
    ResearchPlanDraft,
    ResearchPlanRecord,
    new_plan_id,
)
from app.storage import get_db_config


CREATE_RESEARCH_PLANS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS research_plans (
    plan_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    plan_version INT UNSIGNED NOT NULL,
    objective TEXT NOT NULL,
    plan_json JSON NOT NULL,
    generation_attempts TINYINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_research_plan_task_version (task_id, plan_version),
    INDEX idx_research_plan_task_created (task_id, created_at DESC),
    CONSTRAINT fk_research_plan_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_research_plan_attempts CHECK (
        generation_attempts >= 1 AND generation_attempts <= 3
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


class ResearchRepositoryError(RuntimeError):
    """研究计划持久化不可用或数据不合法。"""


def _plan_payload(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        loaded = json.loads(value)
        if isinstance(loaded, dict):
            return loaded
    raise ResearchRepositoryError("数据库中的 plan_json 不是 JSON 对象。")


def _as_plan(row: dict) -> ResearchPlanRecord:
    return ResearchPlanRecord(
        plan_id=row["plan_id"],
        task_id=row["task_id"],
        plan_version=int(row["plan_version"]),
        plan=ResearchPlanDraft.model_validate(_plan_payload(row["plan_json"])),
        generation_attempts=int(row["generation_attempts"]),
        created_at=row["created_at"],
    )


class MySQLResearchRepository:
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
            raise ResearchRepositoryError(
                f"研究计划数据库操作失败：{getattr(error, 'msg', str(error))}"
            ) from error

    def initialize(self) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(CREATE_RESEARCH_PLANS_TABLE_SQL)

    def create_plan(
        self,
        *,
        task_id: str,
        plan: ResearchPlanDraft,
        generation_attempts: int,
    ) -> ResearchPlanRecord:
        if not 1 <= generation_attempts <= 3:
            raise ResearchRepositoryError("generation_attempts 必须在 1 到 3 之间。")

        plan_id = new_plan_id()
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    "SELECT task_id FROM research_tasks WHERE task_id = %s FOR UPDATE",
                    (task_id,),
                )
                if cursor.fetchone() is None:
                    raise ResearchRepositoryError(f"研究任务不存在：{task_id}")
                cursor.execute(
                    """
                    SELECT COALESCE(MAX(plan_version), 0) + 1 AS next_version
                    FROM research_plans WHERE task_id = %s
                    """,
                    (task_id,),
                )
                plan_version = int(cursor.fetchone()["next_version"])
                cursor.execute(
                    """
                    INSERT INTO research_plans (
                        plan_id, task_id, plan_version, objective,
                        plan_json, generation_attempts
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        plan_id,
                        task_id,
                        plan_version,
                        plan.objective,
                        json.dumps(plan.model_dump(mode="json"), ensure_ascii=False),
                        generation_attempts,
                    ),
                )
        record = self.get_latest_plan(task_id)
        if record is None:
            raise ResearchRepositoryError("研究计划创建后无法读取。")
        return record

    def get_latest_plan(self, task_id: str) -> ResearchPlanRecord | None:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    """
                    SELECT * FROM research_plans
                    WHERE task_id = %s
                    ORDER BY plan_version DESC LIMIT 1
                    """,
                    (task_id,),
                )
                row = cursor.fetchone()
        return _as_plan(row) if row else None

