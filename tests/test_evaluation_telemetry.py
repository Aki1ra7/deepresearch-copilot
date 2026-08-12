import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.evaluation.results import EvaluationExecutionStatus
from app.evaluation.telemetry import (
    INPUT_PRICE_ENV,
    OUTPUT_PRICE_ENV,
    RuntimeUsageTracker,
    record_assistant_call,
    record_model_message,
    record_tool_call,
    reset_runtime_tracking,
    start_runtime_tracking,
    write_runtime_metrics,
)


def _message(message_id: str, input_tokens: int, output_tokens: int):
    return SimpleNamespace(
        id=message_id,
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
        response_metadata={},
    )


def test_runtime_tracker_deduplicates_messages_and_counts_tools(monkeypatch):
    monkeypatch.setenv(INPUT_PRICE_ENV, "0.5")
    monkeypatch.setenv(OUTPUT_PRICE_ENV, "2.0")
    tracker = RuntimeUsageTracker()
    message = _message("msg-1", 1_000_000, 500_000)

    tracker.record_model_message(message)
    tracker.record_model_message(message)
    tracker.record_tool("execute_sql_query")
    tracker.record_tool("execute_sql_query")
    tracker.record_assistant("database_query_agent")
    now = datetime.now(timezone.utc)
    artifact = tracker.build_artifact(
        task_id="task-1",
        status=EvaluationExecutionStatus.SUCCEEDED,
        started_at=now,
        completed_at=now,
        duration_seconds=1.25,
    )

    assert artifact.model_call_count == 1
    assert artifact.token_usage.total_tokens == 1_500_000
    assert artifact.tool_call_counts == {"execute_sql_query": 2}
    assert artifact.assistant_call_counts == {"database_query_agent": 1}
    assert artifact.estimated_cost == 1.5


def test_missing_pricing_is_unknown_not_zero(monkeypatch):
    monkeypatch.delenv(INPUT_PRICE_ENV, raising=False)
    monkeypatch.delenv(OUTPUT_PRICE_ENV, raising=False)
    tracker = RuntimeUsageTracker()
    tracker.record_model_message(_message("msg-1", 100, 20))
    now = datetime.now(timezone.utc)

    artifact = tracker.build_artifact(
        task_id="task-1",
        status=EvaluationExecutionStatus.SUCCEEDED,
        started_at=now,
        completed_at=now,
        duration_seconds=1,
    )

    assert artifact.estimated_cost is None
    assert artifact.pricing.configured is False


def test_context_tracker_is_isolated_and_runtime_artifact_is_valid_json(tmp_path):
    tracker, token = start_runtime_tracking()
    try:
        record_model_message(_message("msg-1", 10, 5))
        record_tool_call("tavily_search")
        record_assistant_call("network_search_agent")
    finally:
        reset_runtime_tracking(token)

    record_model_message(_message("outside", 999, 999))
    now = datetime.now(timezone.utc)
    artifact = tracker.build_artifact(
        task_id="task-2",
        status=EvaluationExecutionStatus.FAILED,
        started_at=now,
        completed_at=now,
        duration_seconds=2,
    )
    path = write_runtime_metrics(tmp_path, artifact)
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["token_usage"]["total_tokens"] == 15
    assert payload["tool_call_counts"] == {"tavily_search": 1}
    assert payload["status"] == "failed"


def test_invalid_negative_pricing_is_rejected(monkeypatch):
    monkeypatch.setenv(INPUT_PRICE_ENV, "-1")
    monkeypatch.setenv(OUTPUT_PRICE_ENV, "2")
    tracker = RuntimeUsageTracker()
    now = datetime.now(timezone.utc)

    with pytest.raises(ValueError, match="必须是非负数字"):
        tracker.build_artifact(
            task_id="task-3",
            status=EvaluationExecutionStatus.SUCCEEDED,
            started_at=now,
            completed_at=now,
            duration_seconds=1,
        )
