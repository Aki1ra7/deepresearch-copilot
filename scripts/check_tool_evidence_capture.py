"""真实 Tavily + MySQL 工具证据化联合验收。"""

from __future__ import annotations

import uuid

from mysql.connector import connect

from app.api.context import reset_task_context, set_task_context
from app.evidence import DataOrigin, EvidenceSourceType, MySQLEvidenceRepository
from app.storage import get_db_config
from app.tasking.repository import MySQLTaskRepository
from app.tools.db_tools import execute_sql_query
from app.tools.tavily_tool import internet_search


def main() -> None:
    task_repository = MySQLTaskRepository()
    evidence_repository = MySQLEvidenceRepository()
    task_repository.ensure_schema()
    evidence_repository.initialize()
    task_id = str(uuid.uuid4())
    thread_id = f"m2-tool-probe-{uuid.uuid4().hex[:8]}"

    task_repository.create_task(
        task_id=task_id,
        thread_id=thread_id,
        query_text="[M2-2 probe] Tavily and SQL evidence capture",
        output_dir=f"output/session_{thread_id}/task_{task_id}",
    )

    try:
        token = set_task_context(task_id)
        try:
            sql_result = execute_sql_query.invoke(
                {
                    "query": (
                        "SELECT COUNT(*) AS order_count, "
                        "MIN(order_date) AS min_date, MAX(order_date) AS max_date "
                        "FROM robot_sales_orders"
                    )
                }
            )
            web_result = internet_search.invoke(
                {
                    "query": (
                        "International Federation of Robotics World Robotics "
                        "2025 China industrial robot installations"
                    ),
                    "topic": "general",
                    "max_results": 2,
                    "include_raw_content": False,
                }
            )
        finally:
            reset_task_context(token)

        if "[证据ID:" not in sql_result:
            raise RuntimeError("SQL 工具结果未返回证据 ID")
        capture_payload = web_result.get("evidence_capture", {})
        if capture_payload.get("recorded_count", 0) < 1:
            raise RuntimeError(f"Tavily 网页证据未写入：{capture_payload}")

        evidence = evidence_repository.list_evidence(task_id, limit=20)
        sql_evidence = [
            item for item in evidence if item.source_type == EvidenceSourceType.DATABASE
        ]
        web_evidence = [
            item for item in evidence if item.source_type == EvidenceSourceType.WEB
        ]
        if len(sql_evidence) != 1:
            raise RuntimeError(f"SQL 证据数量错误：{len(sql_evidence)}")
        if len(web_evidence) < 1:
            raise RuntimeError("没有持久化网页证据")
        if sql_evidence[0].data_origin != DataOrigin.SYNTHETIC:
            raise RuntimeError("机器人 SQL 证据未标记为 synthetic")
        if not sql_evidence[0].source_query or "LIMIT" not in sql_evidence[0].source_query:
            raise RuntimeError("SQL 证据未保存实际执行的 LIMIT 查询")
        if any(item.source_url is None for item in web_evidence):
            raise RuntimeError("网页证据缺少 URL")

        print("sql_tool_capture=OK")
        print(f"sql_evidence_count={len(sql_evidence)}")
        print("sql_origin=synthetic")
        print("tavily_tool_capture=OK")
        print(f"web_evidence_count={len(web_evidence)}")
        print("m2_2_tool_evidence=OK")
    finally:
        config = get_db_config().copy()
        config["autocommit"] = True
        with connect(**config) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM research_tasks WHERE task_id = %s",
                    (task_id,),
                )
                cursor.execute(
                    "SELECT COUNT(*) FROM research_evidence WHERE task_id = %s",
                    (task_id,),
                )
                if int(cursor.fetchone()[0]) != 0:
                    raise RuntimeError("M2-2 探针证据未级联清理")
        print("probe_cleanup=OK")


if __name__ == "__main__":
    main()

