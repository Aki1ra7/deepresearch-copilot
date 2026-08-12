"""对本地 MySQL 执行 M4-1 Trace 表、父子关系和脱敏持久化冒烟。"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from dotenv import load_dotenv
from mysql.connector import connect

from app.observability import (
    MySQLTraceRepository,
    build_task_trace_report,
    configure_trace_exporter,
    task_trace,
    traced_operation,
)
from app.storage import get_db_config
from app.tasking import MySQLTaskRepository


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    task_id = str(uuid.uuid4())
    task_repository = MySQLTaskRepository()
    trace_repository = MySQLTraceRepository()
    task_repository.ensure_schema()
    trace_repository.initialize()
    task_repository.create_task(
        task_id=task_id,
        thread_id="m4-1-trace-smoke",
        query_text="M4-1 Trace 持久化冒烟",
        output_dir=f"output/session_m4-1-trace-smoke/task_{task_id}",
    )
    configure_trace_exporter(trace_repository)
    try:
        with task_trace(task_id, "m4-1-trace-smoke"):
            with traced_operation(
                "research.plan",
                operation_type="planning",
                attributes={"research.source.count": 1},
            ):
                pass
        report = build_task_trace_report(
            task_id,
            trace_repository.list_spans(task_id),
        )
        if report.span_count != 2 or report.status.value != "completed":
            raise RuntimeError("Trace 父子 Span 未完整持久化")
        if len(report.roots) != 1 or len(report.roots[0].children) != 1:
            raise RuntimeError("Trace 调用树父子关系不正确")
        print(
            json.dumps(
                {
                    "trace_persistence": "OK",
                    "task_id": task_id,
                    "trace_ids": report.trace_ids,
                    "span_count": report.span_count,
                    "operation_counts": report.operation_counts,
                    "duration_ms": report.total_duration_ms,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        configure_trace_exporter(None)
        config = get_db_config()
        with connect(**config) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM research_tasks WHERE task_id = %s",
                    (task_id,),
                )
            connection.commit()


if __name__ == "__main__":
    main()
