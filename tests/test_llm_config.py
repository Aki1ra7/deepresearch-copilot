"""DeepSeek 配置的离线测试；所有测试均不发送真实模型请求。"""

import pytest

from app.agent import llm


def test_missing_api_key_has_clear_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    llm.get_model.cache_clear()

    with pytest.raises(llm.LLMConfigurationError, match="DEEPSEEK_API_KEY"):
        llm.validate_llm_configuration()


def test_deepseek_model_is_created_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-not-used-for-network")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
    llm.get_model.cache_clear()

    model = llm.get_model()

    assert model.model_name == "deepseek-v4-flash"
    assert model.openai_api_base == "https://api.deepseek.com"
    llm.get_model.cache_clear()
