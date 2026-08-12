"""M4-1 OpenTelemetry Span 的 MySQL 与内存仓储。"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import timezone
from threading import Lock
from typing import Iterator

from mysql.connector import Error, connect
from mysql.connector.abstracts import MySQLConnectionAbstract

from app.observability.models import TraceSpanRecord
from app.storage import get_db_config


CREATE_TRACE_SPANS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS research_trace_spans (
    span_id CHAR(16) PRIMARY KEY,
    trace_id CHAR(32) NOT NULL,
    parent_span_id CHAR(16) NULL,
    task_id CHAR(36) NOT NULL,
    thread_id VARCHAR(64) NULL,
    span_name VARCHAR(255) NOT NULL,
    span_kind VARCHAR(32) NOT NULL,
    status_code VARCHAR(16) NOT NULL,
    status_message VARCHAR(1000) NULL,
    started_at DATETIME(6) NOT NULL,
    ended_at DATETIME(6) NOT NULL,
    duration_ms DECIMAL(16, 3) NOT NULL,
    attributes_json JSON NOT NULL,
    events_json JSON NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    INDEX idx_trace_spans_task_started (task_id, started_at, span_id),
    INDEX idx_trace_spans_trace_started (trace_id, started_at, span_id),
    INDEX idx_trace_spans_task_status (task_id, status_code),
    CONSTRAINT fk_trace_spans_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_trace_span_status CHECK (
        status_code IN ('unset', 'ok', 'error')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


class TraceRepositoryError(RuntimeError):
    """Trace 表初始化、写入或查询失败。"""


def _mysql_datetime(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _as_span(row: dict) -> TraceSpanRecord:
    attributes = row["attributes_json"]
    events = row["events_json"]
    if isinstance(attributes, str):
        attributes = json.loads(attributes)
    if isinstance(events, str):
        events = json.loads(events)
    started_at = row["started_at"]
    ended_at = row["ended_at"]
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    if ended_at.tzinfo is None:
        ended_at = ended_at.replace(tzinfo=timezone.utc)
    return TraceSpanRecord(
        trace_id=row["trace_id"],
        span_id=row["span_id"],
        parent_span_id=row["parent_span_id"],
        task_id=row["task_id"],
        thread_id=row["thread_id"],
        name=row["span_name"],
        kind=row["span_kind"],
        status_code=row["status_code"],
        status_message=row["status_message"],
        started_at=started_at,
        ended_at=ended_at,
        duration_ms=float(row["duration_ms"]),
        attributes=attributes,
        events=events,
    )


class MySQLTraceRepository:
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
            raise TraceRepositoryError(
                f"Trace 数据库操作失败：{getattr(error, 'msg', str(error))}"
            ) from error

    def initialize(self) -> None:
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(CREATE_TRACE_SPANS_TABLE_SQL)

    def save_spans(self, spans: list[TraceSpanRecord]) -> None:
        if not spans:
            return
        with self._connection() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO research_trace_spans (
                        span_id, trace_id, parent_span_id, task_id, thread_id,
                        span_name, span_kind, status_code, status_message,
                        started_at, ended_at, duration_ms,
                        attributes_json, events_json
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s
                    )
                    ON DUPLICATE KEY UPDATE
                        status_code = VALUES(status_code),
                        status_message = VALUES(status_message),
                        ended_at = VALUES(ended_at),
                        duration_ms = VALUES(duration_ms),
                        attributes_json = VALUES(attributes_json),
                        events_json = VALUES(events_json)
                    """,
                    [
                        (
                            item.span_id,
                            item.trace_id,
                            item.parent_span_id,
                            item.task_id,
                            item.thread_id,
                            item.name,
                            item.kind,
                            item.status_code.value,
                            item.status_message,
                            _mysql_datetime(item.started_at),
                            _mysql_datetime(item.ended_at),
                            item.duration_ms,
                            json.dumps(item.attributes, ensure_ascii=False),
                            json.dumps(
                                [event.model_dump(mode="json") for event in item.events],
                                ensure_ascii=False,
                                default=str,
                            ),
                        )
                        for item in spans
                    ],
                )

    def list_spans(self, task_id: str, *, limit: int = 2_000) -> list[TraceSpanRecord]:
        with self._connection() as connection:
            with connection.cursor(dictionary=True) as cursor:
                cursor.execute(
                    """
                    SELECT * FROM research_trace_spans
                    WHERE task_id = %s
                    ORDER BY started_at ASC, span_id ASC
                    LIMIT %s
                    """,
                    (task_id, limit),
                )
                rows = cursor.fetchall()
        return [_as_span(row) for row in rows]


class InMemoryTraceRepository:
    """供离线测试和 API 合约测试复用的内存仓储。"""

    def __init__(self) -> None:
        self.spans: dict[str, TraceSpanRecord] = {}
        self._lock = Lock()

    def initialize(self) -> None:
        return None

    def save_spans(self, spans: list[TraceSpanRecord]) -> None:
        with self._lock:
            for item in spans:
                self.spans[item.span_id] = item

    def list_spans(self, task_id: str, *, limit: int = 2_000) -> list[TraceSpanRecord]:
        with self._lock:
            records = [
                item for item in self.spans.values() if item.task_id == task_id
            ]
        return sorted(records, key=lambda item: (item.started_at, item.span_id))[:limit]
