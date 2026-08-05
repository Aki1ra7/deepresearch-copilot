"""环境变量配置判定的单元测试。"""

from app.config import is_configured_value


def test_empty_and_placeholder_values_are_not_configured() -> None:
    assert is_configured_value(None) is False
    assert is_configured_value("") is False
    assert is_configured_value("你的_API_KEY") is False
    assert is_configured_value("http://your-ragflow-host") is False


def test_realistic_values_are_configured() -> None:
    assert is_configured_value("sk-test-value") is True
    assert is_configured_value("https://ragflow.internal.example") is True
