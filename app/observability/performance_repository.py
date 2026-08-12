"""M4-2 任务性能与成本快照的 MySQL/内存仓储。"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Lock
from typing import Iterator

from mysql.connector import Error, connect
from mysql.connector.abstracts import MySQLConnectionAbstract

from app.observability.performance import TaskPerformanceRecord
from app.storage import get_db_config


CREATE_TASK_METRICS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS research_task_metrics (
    task_id CHAR(36) PRIMARY KEY,
    schema_version VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL,
    provider VARCHAR(80) NOT NULL,
    model_name VARCHAR(200) NOT NULL,
    started_at DATETIME(6) NOT NULL,
    completed_at DATETIME(6) NOT NULL,
    queue_wait_seconds DECIMAL(16, 6) NOT NULL,
    duration_seconds DECIMAL(16, 6) NOT NULL,
    input_tokens BIGINT UNSIGNED NOT NULL,
    output_tokens BIGINT UNSIGNED NOT NULL,
    total_tokens BIGINT UNSIGNED NOT NULL,
    model_call_count INT UNSIGNED NOT NULL,
    estimated_cost_usd DECIMAL(20, 8) NULL,
    pricing_json JSON NOT NULL,
    tool_call_counts_json JSON NOT NULL,
    tool_error_counts_json JSON NOT NULL,
    assistant_call_counts_json JSON NOT NULL,
    operation_metrics_json JSON NOT NULL,
    recorded_at DATETIME(6) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    INDEX idx_task_metrics_completed (completed_at DESC),
    INDEX idx_task_metrics_status_completed (status, completed_at DESC),
    INDEX idx_task_metrics_model_completed (provider, model_name, completed_at DESC),
    CONSTRAINT fk_task_metrics_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_task_metrics_status CHECK (
        status IN ('succeeded', 'failed', 'cancelled', 'skipped')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


class PerformanceRepositoryError(RuntimeError):
    """任务指标表初始化、写入或查询失败。"""


def _mysql_datetime(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _json_value(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def _decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def _as_performance(row: dict) -> TaskPerformanceRecord:
    started_at = row["started_at"]
    completed_at = row["completed_at"]
    recorded_at = row["recorded_at"]
    timestamps = [started_at, completed_at, recorded_at]
    for index, value in enumerate(timestamps):
        if value.tzinfo is None:
            timestamps[index] = value.replace(tzinfo=timezone.utc)
    return TaskPerformanceRecord(
        schema_version=row["schema_version"],
        task_id=row["task_id"],
        status=row["status"],
        provider=row["provider"],
        model=row["model_name"],
        started_at=timestamps[0],
        completed_at=timestamps[1],
        queue_wait_seconds=float(row["queue_wait_seconds"]),
        duration_seconds=float(row["duration_seconds"]),
        token_usage={
            "input_tokens": int(row["input_tokens"]),
            "output_tokens": int(row["output_tokens"]),
            "total_tokens": int(row["total_tokens"]),
        },
        model_call_count=int(row["model_call_count"]),
        estimated_cost=(
            float(row["estimated_cost_usd"])
            if row["estimated_cost_usd"] is not None
            else None
        ),
        pricing=_decoded(row["pricing_json"]),
        tool_call_counts=_decoded(row["tool_call_counts_json"]),
        tool_error_counts=_decoded(row["tool_error_counts_json"]),
        assistant_call_counts=_decoded(row["assistant_call_counts_json"]),
        operation_metrics=_decoded(row["operation_metrics_json"]),
        recorded_at=timestamps[2],
    )


class MySQLPerformanceRepository:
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
            raise PerformanceRepositoryError(
                f"指标数据库操作失败：{getattr(error, 'msg', str(error))}"
            ) from error

    def initialize(self) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(CREATE_TASK_METRICS_TABLE_SQL)

    def upsert(self, item: TaskPerformanceRecord) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO research_task_metrics (
                        task_id, schema_version, status, provider, model_name,
                        started_at, completed_at, queue_wait_seconds,
                        duration_seconds, input_tokens, output_tokens, total_tokens,
                        model_call_count, estimated_cost_usd, pricing_json,
                        tool_call_counts_json, tool_error_counts_json,
                        assistant_call_counts_json, operation_metrics_json, recorded_at
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s,
                        %s, %s, %s
                    )
                    ON DUPLICATE KEY UPDATE
                        status = VALUES(status),
                        provider = VALUES(provider),
                        model_name = VALUES(model_name),
                        started_at = VALUES(started_at),
                        completed_at = VALUES(completed_at),
                        queue_wait_seconds = VALUES(queue_wait_seconds),
                        duration_seconds = VALUES(duration_seconds),
                        input_tokens = VALUES(input_tokens),
                        output_tokens = VALUES(output_tokens),
                        total_tokens = VALUES(total_tokens),
                        model_call_count = VALUES(model_call_count),
                        estimated_cost_usd = VALUES(estimated_cost_usd),
                        pricing_json = VALUES(pricing_json),
                        tool_call_counts_json = VALUES(tool_call_counts_json),
                        tool_error_counts_json = VALUES(tool_error_counts_json),
                        assistant_call_counts_json = VALUES(assistant_call_counts_json),
                        operation_metrics_json = VALUES(operation_metrics_json),
                        recorded_at = VALUES(recorded_at)
                    """,
                    (
                        item.task_id,
                        item.schema_version,
                        item.status.value,
                        item.provider,
                        item.model,
                        _mysql_datetime(item.started_at),
                        _mysql_datetime(item.completed_at),
                        item.queue_wait_seconds,
                        item.duration_seconds,
                        item.token_usage.input_tokens,
                        item.token_usage.output_tokens,
                        item.token_usage.total_tokens,
                        item.model_call_count,
                        item.estimated_cost,
                        _json_value(item.pricing.model_dump(mode="json")),
                        _json_value(item.tool_call_counts),
                        _json_value(item.tool_error_counts),
                        _json_value(item.assistant_call_counts),
                        _json_value(
                            {
                                key: value.model_dump(mode="json")
                                for key, value in item.operation_metrics.items()
                            }
                        ),
                        _mysql_datetime(item.recorded_at),
                    ),
                )

    def get(self, task_id: str) -> TaskPerformanceRecord | None:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    "SELECT * FROM research_task_metrics WHERE task_id = %s",
                    (task_id,),
                )
                row = cursor.fetchone()
        return _as_performance(row) if row else None

    def list_since(
        self,
        since: datetime,
        *,
        limit: int = 10_000,
    ) -> list[TaskPerformanceRecord]:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    """
                    SELECT * FROM research_task_metrics
                    WHERE completed_at >= %s
                    ORDER BY completed_at DESC
                    LIMIT %s
                    """,
                    (_mysql_datetime(since), limit),
                )
                rows = cursor.fetchall()
        return [_as_performance(row) for row in rows]


class InMemoryPerformanceRepository:
    def __init__(self) -> None:
        self.records: dict[str, TaskPerformanceRecord] = {}
        self._lock = Lock()

    def initialize(self) -> None:
        return None

    def upsert(self, item: TaskPerformanceRecord) -> None:
        with self._lock:
            self.records[item.task_id] = item

    def get(self, task_id: str) -> TaskPerformanceRecord | None:
        with self._lock:
            return self.records.get(task_id)

    def list_since(
        self,
        since: datetime,
        *,
        limit: int = 10_000,
    ) -> list[TaskPerformanceRecord]:
        with self._lock:
            records = [
                item for item in self.records.values() if item.completed_at >= since
            ]
        return sorted(records, key=lambda item: item.completed_at, reverse=True)[:limit]
