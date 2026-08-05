"""真实 MySQL 任务持久化、状态转换、跨连接读取和重启恢复验收。"""

from __future__ import annotations

import uuid

from mysql.connector import connect

from app.tasking.models import TaskStatus
from app.tasking.repository import MySQLTaskRepository
from app.tools.db_tools import get_db_config


def main() -> None:
    repository = MySQLTaskRepository()
    repository.ensure_schema()
    success_task_id = str(uuid.uuid4())
    interrupted_task_id = str(uuid.uuid4())
    thread_id = f"m1-probe-{uuid.uuid4().hex[:12]}"

    try:
        queued = repository.create_task(
            task_id=success_task_id,
            thread_id=thread_id,
            query_text="[M1 probe] success lifecycle",
            output_dir=f"output/session_{thread_id}/task_{success_task_id}",
        )
        if queued.status != TaskStatus.QUEUED:
            raise RuntimeError(f"queued 状态错误：{queued.status}")

        running = repository.transition(success_task_id, TaskStatus.RUNNING)
        if running.status != TaskStatus.RUNNING or running.started_at is None:
            raise RuntimeError("running 状态或 started_at 未持久化")

        succeeded = repository.transition(
            success_task_id,
            TaskStatus.SUCCEEDED,
            result_text="M1_PERSISTENCE_OK",
        )
        if succeeded.status != TaskStatus.SUCCEEDED or succeeded.completed_at is None:
            raise RuntimeError("succeeded 状态或 completed_at 未持久化")

        second_connection = MySQLTaskRepository().get_task(success_task_id)
        if not second_connection or second_connection.result_text != "M1_PERSISTENCE_OK":
            raise RuntimeError("新仓储连接无法读取已提交任务")

        repository.create_task(
            task_id=interrupted_task_id,
            thread_id=thread_id,
            query_text="[M1 probe] restart recovery",
            output_dir=f"output/session_{thread_id}/task_{interrupted_task_id}",
        )
        repository.transition(interrupted_task_id, TaskStatus.RUNNING)
        recovered_count = repository.recover_incomplete_tasks()
        interrupted = repository.get_task(interrupted_task_id)
        if (
            recovered_count < 1
            or interrupted is None
            or interrupted.status != TaskStatus.FAILED
            or interrupted.error_code != "service_restarted"
        ):
            raise RuntimeError("进程中断任务未恢复为 failed/service_restarted")

        print("queued=OK")
        print("running=OK")
        print("succeeded=OK")
        print("cross_connection_read=OK")
        print("restart_recovery=OK")
        print("task_persistence=OK")
    finally:
        config = get_db_config().copy()
        config["autocommit"] = True
        with connect(**config) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM research_tasks WHERE task_id IN (%s, %s)",
                    (success_task_id, interrupted_task_id),
                )


if __name__ == "__main__":
    main()
