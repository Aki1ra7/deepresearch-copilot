"""验证运行中后端可以通过 HTTP 查询 MySQL 中的持久化任务。"""

from __future__ import annotations

import uuid

import requests
from mysql.connector import connect

from app.tasking.models import TaskStatus
from app.tasking.repository import MySQLTaskRepository
from app.tools.db_tools import get_db_config


API_BASE_URL = "http://127.0.0.1:8000"


def main() -> None:
    repository = MySQLTaskRepository()
    repository.ensure_schema()
    task_id = str(uuid.uuid4())
    thread_id = f"m1-api-probe-{uuid.uuid4().hex[:12]}"

    try:
        repository.create_task(
            task_id=task_id,
            thread_id=thread_id,
            query_text="[M1 API probe] persisted task query",
            output_dir=f"output/session_{thread_id}/task_{task_id}",
        )
        repository.transition(task_id, TaskStatus.RUNNING)
        repository.transition(
            task_id,
            TaskStatus.SUCCEEDED,
            result_text="M1_TASK_API_OK",
        )

        task_response = requests.get(
            f"{API_BASE_URL}/api/tasks/{task_id}",
            timeout=10,
        )
        task_response.raise_for_status()
        task_payload = task_response.json()
        if (
            task_payload.get("status") != "succeeded"
            or task_payload.get("result") != "M1_TASK_API_OK"
        ):
            raise RuntimeError(f"任务详情接口结果不正确：{task_payload}")

        list_response = requests.get(
            f"{API_BASE_URL}/api/tasks",
            params={"thread_id": thread_id, "limit": 1},
            timeout=10,
        )
        list_response.raise_for_status()
        tasks = list_response.json().get("tasks", [])
        if not tasks or tasks[0].get("task_id") != task_id:
            raise RuntimeError(f"任务历史接口结果不正确：{tasks}")

        print("task_detail_api=OK")
        print("task_history_api=OK")
        print("task_api_persistence=OK")
    finally:
        config = get_db_config().copy()
        config["autocommit"] = True
        with connect(**config) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM research_tasks WHERE task_id = %s",
                    (task_id,),
                )


if __name__ == "__main__":
    main()
