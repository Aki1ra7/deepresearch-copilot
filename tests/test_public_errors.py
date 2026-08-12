"""M4-5 用户错误分类、敏感信息脱敏与历史任务兼容测试。"""

from app.api.errors import (
    classify_exception,
    classify_stored_error,
    redact_sensitive_text,
    sanitize_event_data,
)


def test_error_classification_returns_actionable_stable_contract() -> None:
    timeout = classify_exception(TimeoutError("DeepSeek timed out"))
    database = classify_exception(RuntimeError("Can't connect to MySQL server"))
    sql = classify_exception(RuntimeError("SQLSecurityError: 只读规则拒绝"))

    assert timeout.code == "MODEL_TIMEOUT"
    assert timeout.retryable is True
    assert timeout.suggestion
    assert database.code == "DATABASE_UNAVAILABLE"
    assert sql.code == "SQL_REJECTED"


def test_redaction_removes_secrets_paths_and_traceback_details() -> None:
    raw = (
        "api_key=super-secret C:\\Users\\admin\\project\\.env "
        "/home/runner/work/app.py\nTraceback (most recent call last):"
    )
    safe = redact_sensitive_text(raw)

    assert "super-secret" not in safe
    assert "C:\\Users" not in safe
    assert "/home/runner" not in safe
    assert "Traceback" not in safe
    assert "[REDACTED]" in safe
    assert "[LOCAL_PATH]" in safe


def test_monitor_event_data_is_recursively_sanitized() -> None:
    safe = sanitize_event_data(
        {
            "api_key": "secret-value",
            "args": {
                "path": "C:\\Users\\admin\\private.pdf",
                "query": "正常业务问题",
            },
        }
    )

    assert safe["api_key"] == "[REDACTED]"
    assert safe["args"]["path"] == "[LOCAL_PATH]"
    assert safe["args"]["query"] == "正常业务问题"


def test_legacy_stored_exception_is_not_returned_verbatim() -> None:
    public = classify_stored_error(
        "RuntimeError",
        "api_key=secret C:\\Users\\admin\\project\\private.py",
    )

    assert public.code == "TASK_EXECUTION_FAILED"
    assert "secret" not in public.message
    assert "C:\\Users" not in public.message
