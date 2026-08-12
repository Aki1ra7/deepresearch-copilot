from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.observability import (
    AgentTraceCallbackHandler,
    InMemoryTraceRepository,
    build_task_trace_report,
    configure_trace_exporter,
    task_trace,
    traced_database,
    traced_operation,
    traced_tool,
)


TASK_ID = "00000000-0000-0000-0000-000000000041"


@pytest.fixture()
def trace_repository():
    repository = InMemoryTraceRepository()
    configure_trace_exporter(repository)
    yield repository
    configure_trace_exporter(None)


def test_task_trace_builds_parent_child_tree_with_durations(trace_repository):
    with task_trace(TASK_ID, "trace-thread"):
        with traced_operation("research.plan", operation_type="planning"):
            pass

    report = build_task_trace_report(
        TASK_ID,
        trace_repository.list_spans(TASK_ID),
    )

    assert report.status.value == "completed"
    assert report.span_count == 2
    assert report.operation_counts == {"planning": 1, "task": 1}
    assert report.total_duration_ms is not None
    assert len(report.roots) == 1
    assert report.roots[0].span.name == "research.task"
    assert report.roots[0].children[0].span.name == "research.plan"
    assert report.roots[0].children[0].span.duration_ms >= 0


def test_trace_errors_are_redacted_and_do_not_store_workload_content(
    trace_repository,
):
    with pytest.raises(RuntimeError, match="API 调用失败"):
        with task_trace(TASK_ID, "trace-thread"):
            with traced_operation(
                "gen_ai.chat",
                operation_type="model",
                attributes={"gen_ai.request.model": "test-model"},
            ):
                raise RuntimeError("API 调用失败 api_key=super-secret-value")

    serialized = "\n".join(
        item.model_dump_json() for item in trace_repository.list_spans(TASK_ID)
    )
    assert "super-secret-value" not in serialized
    assert "api_key" not in serialized
    assert "TASK_EXECUTION_FAILED" in serialized
    assert '"status_code":"error"' in serialized


def test_langchain_callback_records_model_tokens_without_messages(trace_repository):
    handler = AgentTraceCallbackHandler()
    run_id = uuid4()
    with task_trace(TASK_ID, "trace-thread"):
        handler.on_chat_model_start(
            {},
            [[SimpleNamespace(content="不得进入 trace")]],
            run_id=run_id,
            metadata={"ls_model_name": "deepseek-test"},
        )
        handler.on_llm_end(
            SimpleNamespace(
                llm_output={
                    "token_usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 5,
                    }
                }
            ),
            run_id=run_id,
        )

    model_span = next(
        item
        for item in trace_repository.list_spans(TASK_ID)
        if item.attributes.get("operation.type") == "model"
    )
    assert model_span.attributes["gen_ai.usage.input_tokens"] == 12
    assert model_span.attributes["gen_ai.usage.output_tokens"] == 5
    assert "不得进入 trace" not in model_span.model_dump_json()


def test_tool_and_database_decorators_capture_duration_without_arguments(
    trace_repository,
):
    @traced_tool("execute_sql_query", category="database")
    @traced_database("SELECT")
    def execute(query: str) -> str:
        return "ok"

    with task_trace(TASK_ID, "trace-thread"):
        assert execute("SELECT secret_column FROM private_table") == "ok"

    report = build_task_trace_report(
        TASK_ID,
        trace_repository.list_spans(TASK_ID),
    )
    assert report.operation_counts == {"database": 1, "task": 1, "tool": 1}
    serialized = report.model_dump_json()
    assert "secret_column" not in serialized
    assert report.roots[0].children[0].span.name == "tool.execute_sql_query"
    assert report.roots[0].children[0].children[0].span.name == "db.mysql.SELECT"
