"""验证 DeepSeek 连接及 Agent 所需的工具调用能力，不输出 API Key。"""

from langchain_core.tools import tool

from app.agent.llm import get_llm_settings, get_model


@tool
def m0_connection_probe(code: str) -> str:
    """Return a local M0 connection probe code."""
    return code


def main() -> None:
    settings = get_llm_settings()
    model = get_model().bind_tools([m0_connection_probe])
    response = model.invoke(
        "这是 Agent 工具调用测试。请必须调用 m0_connection_probe，"
        "参数 code 必须为 DEEPSEEK_TOOL_OK，不要直接文本回答。"
    )

    tool_calls = response.tool_calls
    if not tool_calls:
        raise RuntimeError("DeepSeek 已连接，但本次没有生成工具调用。")

    call = tool_calls[0]
    if call["name"] != "m0_connection_probe":
        raise RuntimeError(f"模型调用了非预期工具: {call['name']}")
    if call["args"].get("code") != "DEEPSEEK_TOOL_OK":
        raise RuntimeError(f"工具参数不符合预期: {call['args']}")

    print(f"provider={settings['provider']}")
    print(f"model={settings['model']}")
    print("tool_call=DEEPSEEK_TOOL_OK")


if __name__ == "__main__":
    main()
