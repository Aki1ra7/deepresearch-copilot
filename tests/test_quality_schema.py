"""M2-5 quality-report DDL and Docker migration contract."""

from pathlib import Path

from app.quality.repository import CREATE_QUALITY_REPORTS_TABLE_SQL


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = PROJECT_ROOT / "docker" / "mysql" / "06-init-quality-report.sql"


def test_quality_schema_is_versioned_and_linked_to_task() -> None:
    ddl = " ".join(CREATE_QUALITY_REPORTS_TABLE_SQL.split()).lower()

    assert "create table if not exists research_quality_reports" in ddl
    assert "report_json json not null" in ddl
    assert "quality_score decimal(5,2) not null" in ddl
    assert "unique key uq_quality_report_task_version" in ddl
    assert "foreign key (task_id) references research_tasks(task_id)" in ddl
    assert "on delete cascade" in ddl


def test_docker_compose_mounts_quality_migration() -> None:
    migration = MIGRATION_PATH.read_text("utf-8").lower()
    compose = (PROJECT_ROOT / "docker" / "docker-compose.yaml").read_text("utf-8")

    assert "create table if not exists research_quality_reports" in migration
    assert "chk_quality_report_score" in migration
    assert "06-init-quality-report.sql" in compose
