"""M2-3 真实 MySQL 计划、Claim 与引用原子写入验收。"""

from __future__ import annotations

import uuid

from mysql.connector import connect

from app.evidence import (
    CitationCreate,
    ClaimCreate,
    ClaimStatus,
    ClaimType,
    ClaimWrite,
    DataOrigin,
    EvidenceCreate,
    EvidenceSourceType,
    MySQLEvidenceRepository,
)
from app.evidence.repository import EvidenceNotFoundError
from app.research.models import ResearchPlanDraft, ResearchSubQuestion
from app.research.repository import MySQLResearchRepository
from app.storage import get_db_config
from app.tasking.repository import MySQLTaskRepository


def build_plan() -> ResearchPlanDraft:
    return ResearchPlanDraft(
        objective="验证机器人订单数量与日期范围",
        subquestions=[
            ResearchSubQuestion(
                question_id="Q1",
                question="机器人订单总数和日期范围是什么？",
                rationale="建立报告统计口径",
                source_types=[EvidenceSourceType.DATABASE],
                search_queries=["查询订单总数、最早日期和最晚日期"],
                expected_evidence="订单数量、最早日期和最晚日期",
            )
        ],
        report_outline=["统计口径", "事实结论", "限制"],
        constraints=["必须声明业务数据为仿真数据", "事实与推断分离"],
    )


def main() -> None:
    task_repository = MySQLTaskRepository()
    evidence_repository = MySQLEvidenceRepository()
    research_repository = MySQLResearchRepository()
    task_repository.ensure_schema()
    evidence_repository.initialize()
    research_repository.initialize()

    task_id = str(uuid.uuid4())
    other_task_id = str(uuid.uuid4())
    thread_id = f"m2-3-probe-{uuid.uuid4().hex[:8]}"
    task_ids = (task_id, other_task_id)

    try:
        for current_task_id in task_ids:
            task_repository.create_task(
                task_id=current_task_id,
                thread_id=thread_id,
                query_text="[M2-3 probe] plan and claims",
                output_dir=f"output/session_{thread_id}/task_{current_task_id}",
            )

        stored_plan = research_repository.create_plan(
            task_id=task_id,
            plan=build_plan(),
            generation_attempts=2,
        )
        if stored_plan.plan_version != 1 or stored_plan.generation_attempts != 2:
            raise RuntimeError("研究计划版本或生成次数未正确保存")

        own_evidence = evidence_repository.create_evidence(
            EvidenceCreate(
                task_id=task_id,
                source_type=EvidenceSourceType.DATABASE,
                data_origin=DataOrigin.SYNTHETIC,
                title="机器人订单统计",
                excerpt="order_count,min_date,max_date\n720,2024-01-01,2026-06-29",
                source_query=(
                    "SELECT COUNT(*), MIN(order_date), MAX(order_date) "
                    "FROM robot_sales_orders LIMIT 100"
                ),
            )
        )
        foreign_evidence = evidence_repository.create_evidence(
            EvidenceCreate(
                task_id=other_task_id,
                source_type=EvidenceSourceType.DATABASE,
                data_origin=DataOrigin.SYNTHETIC,
                title="其他任务证据",
                excerpt="不能跨任务引用",
                source_query="SELECT COUNT(*) FROM robot_products LIMIT 100",
            )
        )

        valid_write = ClaimWrite(
            claim=ClaimCreate(
                task_id=task_id,
                claim_type=ClaimType.FACT,
                text="仿真订单共有 720 条，日期范围为 2024-01-01 至 2026-06-29。",
                status=ClaimStatus.SUPPORTED,
                confidence_score=0.95,
            ),
            citations=[CitationCreate(evidence_id=own_evidence.evidence_id)],
        )
        claims = evidence_repository.replace_claims(task_id, [valid_write])
        if len(claims) != 1 or len(claims[0].citations) != 1:
            raise RuntimeError("Claim 或 Citation 未完整持久化")

        invalid_write = ClaimWrite(
            claim=ClaimCreate(
                task_id=task_id,
                claim_type=ClaimType.INFERENCE,
                text="非法跨任务结论",
                status=ClaimStatus.SUPPORTED,
                confidence_score=0.5,
            ),
            citations=[CitationCreate(evidence_id=foreign_evidence.evidence_id)],
        )
        try:
            evidence_repository.replace_claims(task_id, [invalid_write])
        except EvidenceNotFoundError:
            pass
        else:
            raise RuntimeError("跨任务 Claim 引用未被拒绝")

        preserved = MySQLEvidenceRepository().list_claims(task_id)
        if len(preserved) != 1 or preserved[0].text != valid_write.claim.text:
            raise RuntimeError("非法批次导致原有 Claim 被部分覆盖")
        if MySQLResearchRepository().get_latest_plan(task_id) is None:
            raise RuntimeError("新连接无法读取研究计划")

        print("research_plan_persistence=OK")
        print("claim_batch_persistence=OK")
        print("claim_citation_link=OK")
        print("cross_task_claim_guard=OK")
        print("atomic_replace_guard=OK")
        print("m2_3_research_contract=OK")
    finally:
        config = get_db_config().copy()
        config["autocommit"] = True
        with connect(**config) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM research_tasks WHERE task_id IN (%s, %s)",
                    task_ids,
                )
                for table_name in (
                    "research_plans",
                    "research_evidence",
                    "research_claims",
                    "claim_evidence_links",
                ):
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {table_name} "
                        "WHERE task_id IN (%s, %s)",
                        task_ids,
                    )
                    if int(cursor.fetchone()[0]) != 0:
                        raise RuntimeError(f"探针清理后仍残留 {table_name}")
        print("probe_cleanup=OK")


if __name__ == "__main__":
    main()

