"""M2-3 ResearchPlan DDL 与 Docker 迁移测试。"""

from pathlib import Path

from app.research.repository import CREATE_RESEARCH_PLANS_TABLE_SQL


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = PROJECT_ROOT / "docker" / "mysql" / "05-init-research-plan.sql"


def test_plan_schema_is_versioned_and_linked_to_task() -> None:
    ddl = " ".join(CREATE_RESEARCH_PLANS_TABLE_SQL.split()).lower()

    assert "create table if not exists research_plans" in ddl
    assert "plan_json json not null" in ddl
    assert "generation_attempts tinyint unsigned not null" in ddl
    assert "unique key uq_research_plan_task_version" in ddl
    assert "foreign key (task_id) references research_tasks(task_id)" in ddl
    assert "on delete cascade" in ddl


def test_docker_migration_contains_research_plan_table() -> None:
    migration = MIGRATION_PATH.read_text("utf-8").lower()
    assert "create table if not exists research_plans" in migration
    assert "chk_research_plan_attempts" in migration

