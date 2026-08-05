"""M2-2 提示词必须把工具证据标识传递给主智能体。"""

from pathlib import Path

import yaml


PROMPT_PATH = (
    Path(__file__).resolve().parents[1] / "app" / "prompt" / "prompts.yml"
)


def test_main_and_tool_agents_preserve_evidence_ids() -> None:
    prompts = yaml.safe_load(PROMPT_PATH.read_text("utf-8"))

    assert "证据ID" in prompts["main_agent"]["system_prompt"]
    assert "evidence_capture" in prompts["sub_agents"]["tavily"]["system_prompt"]
    assert "证据ID" in prompts["sub_agents"]["db"]["system_prompt"]
    assert "synthetic" in prompts["sub_agents"]["db"]["system_prompt"]

