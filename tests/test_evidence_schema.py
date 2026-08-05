"""M2-1 证据持久化 DDL 的关键约束测试。"""

from pathlib import Path

from app.evidence.repository import (
    CREATE_CITATIONS_TABLE_SQL,
    CREATE_CLAIMS_TABLE_SQL,
    CREATE_EVIDENCE_TABLE_SQL,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = PROJECT_ROOT / "docker" / "mysql" / "04-init-evidence-store.sql"


def normalized(value: str) -> str:
    return " ".join(value.split()).lower()


def test_evidence_schema_preserves_source_and_provenance() -> None:
    ddl = normalized(CREATE_EVIDENCE_TABLE_SQL)

    assert "create table if not exists research_evidence" in ddl
    assert "source_type varchar(24) not null" in ddl
    assert "data_origin varchar(24) not null" in ddl
    assert "source_url varchar(2048)" in ddl
    assert "source_query text" in ddl
    assert "content_hash char(64) not null" in ddl
    assert "foreign key (task_id) references research_tasks(task_id)" in ddl
    assert "on delete cascade" in ddl


def test_claim_schema_distinguishes_semantics_and_support_state() -> None:
    ddl = normalized(CREATE_CLAIMS_TABLE_SQL)

    assert "claim_type in ('fact', 'inference', 'recommendation')" in ddl
    assert "'draft', 'supported', 'disputed', 'insufficient_evidence'" in ddl
    assert "confidence_score decimal(4,3)" in ddl


def test_citation_schema_prevents_cross_task_links() -> None:
    ddl = normalized(CREATE_CITATIONS_TABLE_SQL)

    assert "primary key (claim_id, evidence_id)" in ddl
    assert "foreign key (claim_id, task_id)" in ddl
    assert "foreign key (evidence_id, task_id)" in ddl
    assert "relationship in ('supports', 'contradicts', 'context')" in ddl


def test_docker_migration_contains_all_m2_1_tables() -> None:
    migration = MIGRATION_PATH.read_text("utf-8").lower()

    assert "create table if not exists research_evidence" in migration
    assert "create table if not exists research_claims" in migration
    assert "create table if not exists claim_evidence_links" in migration

