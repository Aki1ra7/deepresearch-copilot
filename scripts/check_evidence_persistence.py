"""M2-1 真实 MySQL 证据、结论与引用关系验收。"""

from __future__ import annotations

import uuid

from mysql.connector import connect

from app.evidence import (
    CitationCreate,
    ClaimCreate,
    ClaimStatus,
    ClaimType,
    DataOrigin,
    EvidenceCreate,
    EvidenceSourceType,
    MySQLEvidenceRepository,
)
from app.evidence.repository import EvidenceNotFoundError
from app.tasking.repository import MySQLTaskRepository
from app.tools.db_tools import get_db_config


def main() -> None:
    task_repository = MySQLTaskRepository()
    evidence_repository = MySQLEvidenceRepository()
    task_repository.ensure_schema()
    evidence_repository.initialize()

    task_id = str(uuid.uuid4())
    other_task_id = str(uuid.uuid4())
    thread_id = f"m2-evidence-probe-{uuid.uuid4().hex[:8]}"
    task_ids = (task_id, other_task_id)

    try:
        for current_task_id in task_ids:
            task_repository.create_task(
                task_id=current_task_id,
                thread_id=thread_id,
                query_text="[M2-1 probe] evidence persistence",
                output_dir=f"output/session_{thread_id}/task_{current_task_id}",
            )

        web_evidence = evidence_repository.create_evidence(
            EvidenceCreate(
                task_id=task_id,
                source_type=EvidenceSourceType.WEB,
                data_origin=DataOrigin.PUBLIC,
                title="机器人行业公开资料",
                excerpt="公开资料用于验证网页证据的来源字段。",
                source_name="Example",
                source_url="https://example.com/robotics",
                credibility_score=0.7,
            )
        )
        sql_evidence = evidence_repository.create_evidence(
            EvidenceCreate(
                task_id=task_id,
                source_type=EvidenceSourceType.DATABASE,
                data_origin=DataOrigin.SYNTHETIC,
                title="机器人订单收入",
                excerpt="样本订单收入合计为 682,227,320 元。",
                source_locator="deepsearch_db.robot_sales_orders",
                source_query="SELECT SUM(revenue) FROM robot_sales_orders",
                credibility_score=0.9,
                metadata={"unit": "CNY", "dataset": "robotics_demo"},
            )
        )
        foreign_evidence = evidence_repository.create_evidence(
            EvidenceCreate(
                task_id=other_task_id,
                source_type=EvidenceSourceType.DATABASE,
                data_origin=DataOrigin.SYNTHETIC,
                title="另一个任务的证据",
                excerpt="该证据不能被当前任务引用。",
                source_query="SELECT COUNT(*) FROM robot_products",
            )
        )

        claim = evidence_repository.create_claim(
            ClaimCreate(
                task_id=task_id,
                claim_type=ClaimType.FACT,
                text="样本订单收入合计为 682,227,320 元。",
                status=ClaimStatus.SUPPORTED,
                confidence_score=0.9,
            ),
            [
                CitationCreate(evidence_id=sql_evidence.evidence_id),
                CitationCreate(
                    evidence_id=web_evidence.evidence_id,
                    relevance_score=0.5,
                ),
            ],
        )
        if len(claim.citations) != 2:
            raise RuntimeError("结论引用关系未完整写入")

        second_connection = MySQLEvidenceRepository()
        if len(second_connection.list_evidence(task_id)) != 2:
            raise RuntimeError("新连接无法读取证据包")
        if len(second_connection.list_claims(task_id)) != 1:
            raise RuntimeError("新连接无法读取结论")

        try:
            evidence_repository.create_claim(
                ClaimCreate(
                    task_id=task_id,
                    claim_type=ClaimType.INFERENCE,
                    text="非法跨任务引用",
                    status=ClaimStatus.SUPPORTED,
                ),
                [CitationCreate(evidence_id=foreign_evidence.evidence_id)],
            )
        except EvidenceNotFoundError:
            pass
        else:
            raise RuntimeError("跨任务证据引用未被阻止")

        print("evidence_persistence=OK")
        print("claim_persistence=OK")
        print("citation_link=OK")
        print("cross_task_guard=OK")
        print("m2_1_evidence_store=OK")
    finally:
        config = get_db_config().copy()
        config["autocommit"] = True
        with connect(**config) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM research_tasks WHERE task_id IN (%s, %s)",
                    task_ids,
                )
                cursor.execute(
                    "SELECT COUNT(*) FROM research_evidence "
                    "WHERE task_id IN (%s, %s)",
                    task_ids,
                )
                if int(cursor.fetchone()[0]) != 0:
                    raise RuntimeError("删除探针任务后仍残留证据数据")
        print("cascade_cleanup=OK")


if __name__ == "__main__":
    main()
