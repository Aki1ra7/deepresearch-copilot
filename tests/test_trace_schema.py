"""M4-1 Trace DDL 与 Docker 迁移契约。"""

from pathlib import Path

from app.observability import CREATE_TRACE_SPANS_TABLE_SQL


MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "docker"
    / "mysql"
    / "07-init-trace-store.sql"
)


def _normalized(value: str) -> str:
    return " ".join(value.lower().split())


def test_trace_table_has_task_tree_and_status_indexes() -> None:
    ddl = _normalized(CREATE_TRACE_SPANS_TABLE_SQL)

    assert "create table if not exists research_trace_spans" in ddl
    assert "trace_id char(32) not null" in ddl
    assert "parent_span_id char(16) null" in ddl
    assert "index idx_trace_spans_task_started" in ddl
    assert "foreign key (task_id) references research_tasks(task_id)" in ddl
    assert "status_code in ('unset', 'ok', 'error')" in ddl


def test_docker_migration_matches_runtime_trace_contract() -> None:
    migration = _normalized(MIGRATION_PATH.read_text(encoding="utf-8"))

    assert "create table if not exists research_trace_spans" in migration
    assert "index idx_trace_spans_trace_started" in migration
    assert "on delete cascade" in migration
