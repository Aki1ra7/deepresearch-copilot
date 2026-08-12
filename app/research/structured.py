"""DeepSeek JSON 模式 + Pydantic 校验与有限重试。"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import TypeVar

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.evaluation.telemetry import record_model_message
from app.observability import AgentTraceCallbackHandler


StructuredModel = TypeVar("StructuredModel", bound=BaseModel)


class StructuredGenerationError(RuntimeError):
    """模型连续输出不符合结构化契约。"""


async def invoke_structured_with_retry(
    *,
    model: object,
    schema: type[StructuredModel],
    system_prompt: str,
    user_prompt: str,
    max_attempts: int = 2,
    validator: Callable[[StructuredModel], None] | None = None,
) -> tuple[StructuredModel, int]:
    """使用 JSON mode 生成 Pydantic 对象，格式或业务校验失败时有限重试。"""

    if not 1 <= max_attempts <= 3:
        raise ValueError("max_attempts 必须在 1 到 3 之间")

    structured_model = model.with_structured_output(
        schema,
        method="json_mode",
        include_raw=True,
    )
    trace_handler = AgentTraceCallbackHandler()
    invoke_parameters = inspect.signature(structured_model.ainvoke).parameters
    supports_config = "config" in invoke_parameters or any(
        item.kind == inspect.Parameter.VAR_KEYWORD
        for item in invoke_parameters.values()
    )
    errors: list[str] = []
    for attempt in range(1, max_attempts + 1):
        retry_instruction = ""
        if errors:
            retry_instruction = (
                "\n\n上一次输出未通过校验，请修正后重新输出完整 JSON。"
                f"校验错误：{errors[-1][:1_000]}"
            )
        try:
            messages = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt + retry_instruction),
            ]
            if supports_config:
                response = await structured_model.ainvoke(
                    messages,
                    config={
                        "callbacks": [trace_handler],
                        "metadata": {"gen_ai.schema.name": schema.__name__},
                    },
                )
            else:
                response = await structured_model.ainvoke(messages)
            if isinstance(response, dict):
                record_model_message(response.get("raw"))
            else:
                record_model_message(response)
            if isinstance(response, schema):
                parsed = response
                parsing_error = None
            elif isinstance(response, dict):
                parsed = response.get("parsed")
                parsing_error = response.get("parsing_error")
            else:
                parsed = None
                parsing_error = TypeError(
                    f"结构化模型返回了未知类型：{type(response).__name__}"
                )

            if not isinstance(parsed, schema):
                raise ValueError(str(parsing_error or "模型没有返回可解析的 JSON"))
            if validator is not None:
                validator(parsed)
            return parsed, attempt
        except Exception as error:
            errors.append(f"{type(error).__name__}: {error}")

    raise StructuredGenerationError(
        f"{schema.__name__} 连续 {max_attempts} 次生成失败：{errors[-1]}"
    )
