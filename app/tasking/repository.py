"""MySQL 任务仓储：状态转换、重启恢复与产物元数据持久化。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from mysql.connector import Error, connect
from mysql.connector.abstracts import MySQLConnectionAbstract

from app.storage import get_db_config
from app.tasking.models import (
    ArtifactRecord,
    NewArtifact,
    ResearchTask,
    TaskNotFoundError,
    TaskRepositoryError,
    TaskStatus,
    ensure_transition_allowed,
)


CREATE_TASKS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS research_tasks (
    task_id CHAR(36) PRIMARY KEY,
    thread_id VARCHAR(64) NOT NULL,
    query_text TEXT NOT NULL,
    status VARCHAR(16) NOT NULL,
    output_dir VARCHAR(512) NULL,
    result_text LONGTEXT NULL,
    error_code VARCHAR(64) NULL,
    error_message TEXT NULL,
    cancellation_requested_at DATETIME(6) NULL,
    queued_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    started_at DATETIME(6) NULL,
    completed_at DATETIME(6) NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    INDEX idx_research_tasks_thread_created (thread_id, created_at DESC),
    INDEX idx_research_tasks_status_updated (status, updated_at DESC),
    CONSTRAINT chk_research_tasks_status CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_ARTIFACTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS task_artifacts (
    artifact_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    relative_path VARCHAR(700) NOT NULL,
    name VARCHAR(255) NOT NULL,
    media_type VARCHAR(128) NULL,
    size_bytes BIGINT UNSIGNED NOT NULL,
    modified_at DATETIME(6) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_task_artifact_path (task_id, relative_path),
    INDEX idx_task_artifacts_task_created (task_id, created_at DESC),
    CONSTRAINT fk_task_artifacts_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


def _as_task(row: dict) -> ResearchTask:
    return ResearchTask(
        task_id=row["task_id"],
        thread_id=row["thread_id"],
        query_text=row["query_text"],
        status=TaskStatus(row["status"]),
        output_dir=row["output_dir"],
        result_text=row["result_text"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        cancellation_requested_at=row["cancellation_requested_at"],
        queued_at=row["queued_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _as_artifact(row: dict) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_id=int(row["artifact_id"]),
        task_id=row["task_id"],
        relative_path=row["relative_path"],
        name=row["name"],
        media_type=row["media_type"],
        size_bytes=int(row["size_bytes"]),
        modified_at=row["modified_at"],
        created_at=row["created_at"],
    )


class MySQLTaskRepository:
    """使用独立短连接保证状态写入及时提交且不会共享游标。"""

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
            raise TaskRepositoryError(
                f"任务数据库操作失败：{getattr(error, 'msg', str(error))}"
            ) from error

    def initialize(self) -> int:
        """创建任务表，并把上次进程遗留的未完成任务标记为失败。"""

        self.ensure_schema()
        return self.recover_incomplete_tasks()

    def ensure_schema(self) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(CREATE_TASKS_TABLE_SQL)
                cursor.execute(CREATE_ARTIFACTS_TABLE_SQL)

    def recover_incomplete_tasks(self) -> int:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE research_tasks
                    SET status = 'failed',
                        error_code = 'service_restarted',
                        error_message = '服务重启导致任务执行中断，请重新提交任务。',
                        completed_at = UTC_TIMESTAMP(6),
                        updated_at = UTC_TIMESTAMP(6)
                    WHERE status IN ('queued', 'running')
                    """
                )
                return int(cursor.rowcount)

    def create_task(
        self,
        *,
        task_id: str,
        thread_id: str,
        query_text: str,
        output_dir: str,
    ) -> ResearchTask:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO research_tasks (
                        task_id, thread_id, query_text, status, output_dir,
                        queued_at, created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, 'queued', %s,
                        UTC_TIMESTAMP(6), UTC_TIMESTAMP(6), UTC_TIMESTAMP(6)
                    )
                    """,
                    (task_id, thread_id, query_text, output_dir),
                )
        task = self.get_task(task_id)
        if task is None:
            raise TaskRepositoryError("任务创建后无法读取。")
        return task

    def get_task(self, task_id: str) -> ResearchTask | None:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    "SELECT * FROM research_tasks WHERE task_id = %s",
                    (task_id,),
                )
                row = cursor.fetchone()
        return _as_task(row) if row else None

    def list_tasks(
        self,
        *,
        thread_id: str | None = None,
        status: TaskStatus | None = None,
        limit: int = 50,
    ) -> list[ResearchTask]:
        clauses: list[str] = []
        params: list[object] = []
        if thread_id:
            clauses.append("thread_id = %s")
            params.append(thread_id)
        if status:
            clauses.append("status = %s")
            params.append(status.value)

        where_clause = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        query = (
            "SELECT * FROM research_tasks"
            f"{where_clause} ORDER BY created_at DESC LIMIT %s"
        )
        params.append(limit)

        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(query, tuple(params))
                rows = cursor.fetchall()
        return [_as_task(row) for row in rows]

    def transition(
        self,
        task_id: str,
        target: TaskStatus,
        *,
        result_text: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> ResearchTask:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    "SELECT * FROM research_tasks WHERE task_id = %s FOR UPDATE",
                    (task_id,),
                )
                row = cursor.fetchone()
                if not row:
                    raise TaskNotFoundError(f"任务不存在：{task_id}")

                current = TaskStatus(row["status"])
                ensure_transition_allowed(current, target)
                if current != target:
                    started_sql = (
                        "started_at = COALESCE(started_at, UTC_TIMESTAMP(6)),"
                        if target == TaskStatus.RUNNING
                        else ""
                    )
                    completed_sql = (
                        "completed_at = UTC_TIMESTAMP(6),"
                        if target
                        in {
                            TaskStatus.SUCCEEDED,
                            TaskStatus.FAILED,
                            TaskStatus.CANCELLED,
                        }
                        else ""
                    )
                    cursor.execute(
                        f"""
                        UPDATE research_tasks
                        SET status = %s,
                            {started_sql}
                            {completed_sql}
                            result_text = %s,
                            error_code = %s,
                            error_message = %s,
                            updated_at = UTC_TIMESTAMP(6)
                        WHERE task_id = %s
                        """,
                        (
                            target.value,
                            result_text,
                            error_code,
                            error_message,
                            task_id,
                        ),
                    )

                cursor.execute(
                    "SELECT * FROM research_tasks WHERE task_id = %s",
                    (task_id,),
                )
                updated = cursor.fetchone()
        return _as_task(updated)

    def request_cancellation(self, task_id: str) -> ResearchTask:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE research_tasks
                    SET cancellation_requested_at = COALESCE(
                            cancellation_requested_at, UTC_TIMESTAMP(6)
                        ),
                        updated_at = UTC_TIMESTAMP(6)
                    WHERE task_id = %s AND status IN ('queued', 'running')
                    """,
                    (task_id,),
                )
        task = self.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(f"任务不存在：{task_id}")
        return task

    def cancel_if_active(self, task_id: str) -> ResearchTask:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE research_tasks
                    SET status = 'cancelled',
                        cancellation_requested_at = COALESCE(
                            cancellation_requested_at, UTC_TIMESTAMP(6)
                        ),
                        completed_at = UTC_TIMESTAMP(6),
                        updated_at = UTC_TIMESTAMP(6)
                    WHERE task_id = %s AND status IN ('queued', 'running')
                    """,
                    (task_id,),
                )
        task = self.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(f"任务不存在：{task_id}")
        return task

    def replace_artifacts(
        self,
        task_id: str,
        artifacts: list[NewArtifact],
    ) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM task_artifacts WHERE task_id = %s",
                    (task_id,),
                )
                if artifacts:
                    cursor.executemany(
                        """
                        INSERT INTO task_artifacts (
                            task_id, relative_path, name, media_type,
                            size_bytes, modified_at
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                task_id,
                                artifact.relative_path,
                                artifact.name,
                                artifact.media_type,
                                artifact.size_bytes,
                                artifact.modified_at,
                            )
                            for artifact in artifacts
                        ],
                    )

    def list_artifacts(self, task_id: str) -> list[ArtifactRecord]:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    """
                    SELECT * FROM task_artifacts
                    WHERE task_id = %s
                    ORDER BY created_at DESC, artifact_id DESC
                    """,
                    (task_id,),
                )
                rows = cursor.fetchall()
        return [_as_artifact(row) for row in rows]


def utc_datetime_from_timestamp(timestamp: float) -> datetime:
    """将文件系统时间戳转为 MySQL 可保存的 UTC naive datetime。"""

    return datetime.fromtimestamp(timestamp, timezone.utc).replace(tzinfo=None)
