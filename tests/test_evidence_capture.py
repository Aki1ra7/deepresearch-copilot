"""M2-2 工具结果到 Evidence 的标准化测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.evidence.capture import (
    capture_database_evidence,
    capture_web_search_evidence,
    get_sql_evidence_origin,
)
from app.evidence.models import DataOrigin, EvidenceSourceType


class CollectingRepository:
    def __init__(self, *, fail: bool = False) -> None:
        self.created = []
        self.fail = fail

    def create_evidence(self, evidence):
        if self.fail:
            raise RuntimeError("test persistence failure")
        self.created.append(evidence)
        return SimpleNamespace(evidence_id=evidence.evidence_id)


def test_tavily_results_become_individual_web_evidence() -> None:
    repository = CollectingRepository()
    task_id = str(uuid.uuid4())
    response = {
        "response_time": 0.42,
        "results": [
            {
                "title": "机器人报告",
                "url": "https://example.com/reports/robotics",
                "content": "机器人行业公开资料摘要。",
                "score": 0.91,
                "published_date": "2026-01-02T03:04:05Z",
            },
            {"title": "无链接结果", "content": "不能回溯"},
        ],
    }

    report = capture_web_search_evidence(
        query="机器人行业报告",
        topic="general",
        response=response,
        task_id=task_id,
        repository=repository,
    )

    assert report.status == "partial"
    assert report.recorded_count == 1
    assert len(report.warnings) == 1
    evidence = repository.created[0]
    assert evidence.source_type == EvidenceSourceType.WEB
    assert evidence.data_origin == DataOrigin.PUBLIC
    assert str(evidence.source_url) == "https://example.com/reports/robotics"
    assert evidence.metadata["search_query"] == "机器人行业报告"
    assert evidence.metadata["tavily_score"] == 0.91
    assert evidence.published_at is not None


def test_capture_is_skipped_without_task_context() -> None:
    repository = CollectingRepository()

    report = capture_web_search_evidence(
        query="test",
        topic="general",
        response={"results": []},
        repository=repository,
    )

    assert report.status == "skipped"
    assert report.skipped_reason == "no_task_context"
    assert repository.created == []


def test_sql_result_becomes_synthetic_database_evidence(monkeypatch) -> None:
    monkeypatch.setenv("SQL_EVIDENCE_DATA_ORIGIN", "synthetic")
    repository = CollectingRepository()
    task_id = str(uuid.uuid4())

    report = capture_database_evidence(
        task_id=task_id,
        tool_name="execute_sql_query",
        requested_query="SELECT COUNT(*) FROM robot_sales_orders",
        actual_query="SELECT COUNT(*) FROM robot_sales_orders LIMIT 100",
        result_text="COUNT(*)\n720",
        referenced_tables=("robot_sales_orders",),
        statement_type="SELECT",
        returned_rows=1,
        row_truncated=False,
        output_truncated=False,
        limit_rewritten=True,
        repository=repository,
    )

    assert report.status == "recorded"
    evidence = repository.created[0]
    assert evidence.source_type == EvidenceSourceType.DATABASE
    assert evidence.data_origin == DataOrigin.SYNTHETIC
    assert evidence.source_query.endswith("LIMIT 100")
    assert evidence.metadata["returned_rows"] == 1
    assert evidence.metadata["limit_rewritten"] is True


def test_sql_origin_setting_rejects_unknown_value(monkeypatch) -> None:
    monkeypatch.setenv("SQL_EVIDENCE_DATA_ORIGIN", "unknown")

    try:
        get_sql_evidence_origin()
    except ValueError as error:
        assert "SQL_EVIDENCE_DATA_ORIGIN" in str(error)
    else:
        raise AssertionError("非法 SQL 数据性质配置应被拒绝")


def test_persistence_failure_is_reported_without_losing_tool_result() -> None:
    report = capture_database_evidence(
        task_id=str(uuid.uuid4()),
        tool_name="execute_sql_query",
        requested_query="SELECT 1",
        actual_query="SELECT 1 LIMIT 100",
        result_text="1\n1",
        referenced_tables=(),
        statement_type="SELECT",
        returned_rows=1,
        row_truncated=False,
        output_truncated=False,
        limit_rewritten=True,
        repository=CollectingRepository(fail=True),
    )

    assert report.status == "failed"
    assert report.recorded_count == 0
    assert "test persistence failure" in report.warnings[0]

