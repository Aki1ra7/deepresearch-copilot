"""任务持久化 DDL 的关键约束回归测试。"""

from pathlib import Path

from app.tasking.repository import CREATE_ARTIFACTS_TABLE_SQL, CREATE_TASKS_TABLE_SQL


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = PROJECT_ROOT / "docker" / "mysql" / "03-init-task-store.sql"


def test_task_schema_contains_state_and_recovery_fields() -> None:
    normalized = " ".join(CREATE_TASKS_TABLE_SQL.split()).lower()

    assert "create table if not exists research_tasks" in normalized
    assert "task_id char(36) primary key" in normalized
    assert "status varchar(16) not null" in normalized
    assert "error_code varchar(64)" in normalized
    assert "cancellation_requested_at" in normalized
    assert "started_at" in normalized
    assert "completed_at" in normalized
    assert "queued', 'running', 'succeeded', 'failed', 'cancelled" in normalized


def test_artifact_schema_is_linked_to_task() -> None:
    normalized = " ".join(CREATE_ARTIFACTS_TABLE_SQL.split()).lower()

    assert "create table if not exists task_artifacts" in normalized
    assert "foreign key (task_id) references research_tasks(task_id)" in normalized
    assert "on delete cascade" in normalized
    assert "unique key uq_task_artifact_path" in normalized


def test_docker_migration_matches_repository_tables() -> None:
    migration = MIGRATION_PATH.read_text("utf-8").lower()

    assert "create table if not exists research_tasks" in migration
    assert "create table if not exists task_artifacts" in migration
