"""数据库工具的只读事务、超时设置与输出限制测试。"""

from app.evidence.capture import EvidenceCaptureReport
from app.evidence.models import EvidenceSourceType
from app.tools import db_tools
from app.tools.sql_guard import SQLGuardSettings


TEST_SETTINGS = SQLGuardSettings(
    allowed_tables=frozenset({"robot_products"}),
    max_rows=2,
    timeout_ms=1_234,
    max_output_chars=1_000,
    max_query_chars=1_000,
)


class FakeCursor:
    def __init__(self) -> None:
        self.executions: list[tuple[str, tuple | None]] = []
        self.description = [("product_id",), ("product_name",)]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, query: str, params: tuple | None = None) -> None:
        self.executions.append((query, params))

    def fetchmany(self, size: int):
        assert size == 3
        return [("PRD001", "产品一"), ("PRD002", "产品二")]


class FakeConnection:
    def __init__(self) -> None:
        self.fake_cursor = FakeCursor()
        self.in_transaction = False
        self.readonly_values: list[bool] = []
        self.rollback_called = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def cursor(self):
        return self.fake_cursor

    def start_transaction(self, *, readonly: bool) -> None:
        self.readonly_values.append(readonly)
        self.in_transaction = True

    def rollback(self) -> None:
        self.rollback_called = True
        self.in_transaction = False


def test_safe_query_uses_timeout_and_read_only_transaction(monkeypatch) -> None:
    connection = FakeConnection()
    monkeypatch.setattr(db_tools, "get_sql_guard_settings", lambda: TEST_SETTINGS)
    monkeypatch.setattr(db_tools, "get_db_config", lambda: {})
    monkeypatch.setattr(db_tools, "connect", lambda **kwargs: connection)

    result = db_tools.execute_sql_query.invoke(
        {"query": "SELECT product_id, product_name FROM robot_products"}
    )

    assert connection.fake_cursor.executions == [
        ("SET SESSION MAX_EXECUTION_TIME = %s", (1_234,)),
        (
            "SELECT product_id, product_name FROM robot_products LIMIT 2",
            None,
        ),
    ]
    assert connection.readonly_values == [True]
    assert connection.rollback_called is True
    assert result == "product_id,product_name\nPRD001,产品一\nPRD002,产品二"


def test_rejected_query_never_reaches_database(monkeypatch) -> None:
    monkeypatch.setattr(db_tools, "get_sql_guard_settings", lambda: TEST_SETTINGS)

    def fail_if_connected(**kwargs):
        raise AssertionError("不安全 SQL 不应创建数据库连接")

    monkeypatch.setattr(db_tools, "connect", fail_if_connected)

    result = db_tools.execute_sql_query.invoke(
        {"query": "DELETE FROM robot_products"}
    )

    assert result.startswith("SQL 安全策略拒绝：")


def test_output_character_limit_is_reported() -> None:
    settings = SQLGuardSettings(
        allowed_tables=frozenset({"robot_products"}),
        max_rows=10,
        timeout_ms=1_000,
        max_output_chars=20,
        max_query_chars=1_000,
    )

    result = db_tools._format_csv_result(
        ["value"],
        [("x" * 100,)],
        settings,
        truncated=False,
    )

    assert result.startswith("value")
    assert "结果已截断" in result


def test_successful_sql_result_exposes_persisted_evidence_id(monkeypatch) -> None:
    connection = FakeConnection()
    evidence_id = "8dd7ec6f-8f34-41b1-b55f-e28d89d7e2b7"
    captured: dict = {}
    monkeypatch.setattr(db_tools, "get_sql_guard_settings", lambda: TEST_SETTINGS)
    monkeypatch.setattr(db_tools, "get_db_config", lambda: {})
    monkeypatch.setattr(db_tools, "connect", lambda **kwargs: connection)

    def fake_capture(**kwargs):
        captured.update(kwargs)
        return EvidenceCaptureReport(
            source_type=EvidenceSourceType.DATABASE,
            evidence_ids=(evidence_id,),
        )

    monkeypatch.setattr(db_tools, "capture_database_evidence", fake_capture)
    result = db_tools.execute_sql_query.invoke(
        {"query": "SELECT product_id FROM robot_products"}
    )

    assert f"[证据ID: {evidence_id}]" in result
    assert captured["actual_query"].endswith("LIMIT 2")
    assert captured["referenced_tables"] == ("robot_products",)
    assert captured["returned_rows"] == 2
