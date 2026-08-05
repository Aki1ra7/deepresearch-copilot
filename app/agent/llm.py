"""DeepSeek 模型配置和惰性初始化。

DeepSeek 提供 OpenAI 兼容接口，因此项目继续使用 ``langchain-openai``。
这里不在模块导入时创建模型：这样即使开发者尚未填写 API Key，健康检查、
单元测试和前端开发仍可启动；真正执行 Agent 任务时才校验配置。
"""

import os
from functools import lru_cache
from typing import Any

from dotenv import find_dotenv, load_dotenv
from langchain_openai import ChatOpenAI

from app.config import is_configured_value


DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-v4-flash"


class LLMConfigurationError(RuntimeError):
    """DeepSeek 配置缺失或格式不正确时抛出的可读异常。"""


# find_dotenv 会从当前目录向上查找 .env，适合脚本和 Web 服务从不同入口启动的场景。
load_dotenv(find_dotenv())


def _read_float(name: str, default: float) -> float:
    """读取浮点配置，并把格式错误转换为明确的配置提示。"""
    value = os.getenv(name, str(default))
    try:
        return float(value)
    except ValueError as exc:
        raise LLMConfigurationError(f"{name} 必须是数字，当前值为: {value!r}") from exc


def _read_int(name: str, default: int) -> int:
    """读取整数配置，并把格式错误转换为明确的配置提示。"""
    value = os.getenv(name, str(default))
    try:
        return int(value)
    except ValueError as exc:
        raise LLMConfigurationError(f"{name} 必须是整数，当前值为: {value!r}") from exc


def get_llm_settings() -> dict[str, Any]:
    """返回可安全展示的 DeepSeek 运行配置（绝不返回 API Key）。"""
    return {
        "provider": "deepseek",
        "model": os.getenv("DEEPSEEK_MODEL", DEFAULT_MODEL),
        "base_url": os.getenv("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
        "temperature": _read_float("DEEPSEEK_TEMPERATURE", 0.2),
        "timeout_seconds": _read_int("DEEPSEEK_TIMEOUT_SECONDS", 60),
        "max_retries": _read_int("DEEPSEEK_MAX_RETRIES", 2),
        "configured": is_configured_value(os.getenv("DEEPSEEK_API_KEY")),
    }


def validate_llm_configuration() -> dict[str, Any]:
    """校验执行 Agent 所需的配置，并返回模型创建参数。"""
    settings = get_llm_settings()
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not is_configured_value(api_key):
        raise LLMConfigurationError(
            "未配置 DEEPSEEK_API_KEY。请复制 .env.example 为 .env，"
            "再填入 DeepSeek 平台创建的 API Key。"
        )

    if not settings["base_url"].startswith(("https://", "http://")):
        raise LLMConfigurationError("DEEPSEEK_BASE_URL 必须以 http:// 或 https:// 开头。")

    return {**settings, "api_key": api_key}


@lru_cache(maxsize=1)
def get_model() -> ChatOpenAI:
    """按需创建并复用 DeepSeek ChatOpenAI 客户端。"""
    settings = validate_llm_configuration()
    return ChatOpenAI(
        model=settings["model"],
        api_key=settings["api_key"],
        base_url=settings["base_url"],
        temperature=settings["temperature"],
        timeout=settings["timeout_seconds"],
        max_retries=settings["max_retries"],
    )
