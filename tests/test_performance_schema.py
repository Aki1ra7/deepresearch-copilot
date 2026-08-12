"""M4-2 性能指标 DDL 与 Docker 迁移契约。"""

from pathlib import Path

from app.observability import CREATE_TASK_METRICS_TABLE_SQL


MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "docker"
    / "mysql"
    / "08-init-task-metrics.sql"
)


def _normalized(value: str) -> str:
    return " ".join(value.lower().split())


def test_metrics_table_covers_cost_latency_tokens_and_errors() -> None:
    ddl = _normalized(CREATE_TASK_METRICS_TABLE_SQL)

    assert "create table if not exists research_task_metrics" in ddl
    assert "queue_wait_seconds decimal(16, 6) not null" in ddl
    assert "estimated_cost_usd decimal(20, 8) null" in ddl
    assert "tool_error_counts_json json not null" in ddl
    assert "operation_metrics_json json not null" in ddl
    assert "index idx_task_metrics_completed" in ddl
    assert "foreign key (task_id) references research_tasks(task_id)" in ddl


def test_docker_migration_matches_runtime_metrics_contract() -> None:
    migration = _normalized(MIGRATION_PATH.read_text(encoding="utf-8"))

    assert "create table if not exists research_task_metrics" in migration
    assert "index idx_task_metrics_model_completed" in migration
    assert "on delete cascade" in migration
