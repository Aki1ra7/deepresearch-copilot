"""M2-5 real MySQL quality persistence and Claim downgrade probe."""

from __future__ import annotations

import uuid

from dotenv import load_dotenv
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
from app.quality import (
    MySQLQualityRepository,
    build_claim_quality_updates,
    evaluate_research_quality,
)
from app.research.models import ResearchPlanDraft, ResearchSubQuestion
from app.storage import get_db_config
from app.tasking import MySQLTaskRepository


def main() -> None:
    load_dotenv()
    task_id = str(uuid.uuid4())
    task_repository = MySQLTaskRepository()
    evidence_repository = MySQLEvidenceRepository()
    quality_repository = MySQLQualityRepository()
    task_repository.ensure_schema()
    evidence_repository.initialize()
    quality_repository.initialize()

    try:
        task_repository.create_task(
            task_id=task_id,
            thread_id="m2-5-quality-probe",
            query_text="验证无依据数字降级",
            output_dir=f"output/probe/{task_id}",
        )
        evidence = evidence_repository.create_evidence(
            EvidenceCreate(
                task_id=task_id,
                source_type=EvidenceSourceType.DATABASE,
                data_origin=DataOrigin.SYNTHETIC,
                title="仿真订单数量",
                excerpt="total_orders=720",
                source_name="MySQL:deepsearch_db",
                source_locator="deepsearch_db.robot_sales_orders",
                source_query="SELECT COUNT(*) FROM robot_sales_orders LIMIT 100",
                credibility_score=0.9,
            )
        )
        claims = evidence_repository.replace_claims(
            task_id,
            [
                ClaimWrite(
                    claim=ClaimCreate(
                        task_id=task_id,
                        claim_type=ClaimType.FACT,
                        text="仿真订单共 721 条。",
                        status=ClaimStatus.SUPPORTED,
                        confidence_score=0.9,
                    ),
                    citations=[CitationCreate(evidence_id=evidence.evidence_id)],
                )
            ],
        )
        plan = ResearchPlanDraft(
            objective="核验仿真订单数量",
            subquestions=[
                ResearchSubQuestion(
                    question_id="Q1",
                    question="仿真订单数量是多少？",
                    rationale="验证数字证据匹配",
                    source_types=[EvidenceSourceType.DATABASE],
                    search_queries=["仿真订单数量"],
                    expected_evidence="订单总数",
                )
            ],
            report_outline=["核心事实"],
        )
        evaluation = evaluate_research_quality(
            plan=plan,
            evidence=[evidence],
            claims=claims,
        )
        first = quality_repository.create_report(
            task_id=task_id,
            evaluation=evaluation,
        )
        second = quality_repository.create_report(
            task_id=task_id,
            evaluation=evaluation,
        )
        updated = evidence_repository.apply_claim_quality_updates(
            task_id,
            build_claim_quality_updates(evaluation),
        )
        persisted = MySQLQualityRepository().get_latest_report(task_id)

        if evaluation.passed:
            raise RuntimeError("无依据数字未使质量门禁失败")
        if updated[0].status != ClaimStatus.INSUFFICIENT_EVIDENCE:
            raise RuntimeError("Claim 未按预期降级")
        if first.report_version != 1 or second.report_version != 2:
            raise RuntimeError("质量报告版本号不连续")
        if persisted is None or persisted.report_id != second.report_id:
            raise RuntimeError("新连接无法读取最新质量报告")

        print("unsupported_numeric_detection=OK")
        print("claim_uncertainty_downgrade=OK")
        print("quality_report_versioning=OK")
        print("quality_report_persistence=OK")
        print("m2_5_quality_contract=OK")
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
                    "SELECT COUNT(*) FROM research_quality_reports WHERE task_id = %s",
                    (task_id,),
                )
                if int(cursor.fetchone()[0]) != 0:
                    raise RuntimeError("任务删除后仍残留质量报告")
        print("quality_probe_cleanup=OK")


if __name__ == "__main__":
    main()
