"""M0 固定演示集和最低报告质量约束的回归测试。"""

import json
from pathlib import Path

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROMPT_PATH = PROJECT_ROOT / "app" / "prompt" / "prompts.yml"
CASES_PATH = (
    PROJECT_ROOT
    / "data"
    / "robotics_demo"
    / "evaluation"
    / "m0_demo_cases.json"
)


def test_main_agent_prompt_contains_minimum_report_guardrails() -> None:
    prompt = yaml.safe_load(PROMPT_PATH.read_text("utf-8"))["main_agent"][
        "system_prompt"
    ]

    required_phrases = [
        "仿真数据",
        "统计起止日期",
        "SUM(gross_profit_cny) / SUM(net_revenue_cny)",
        "可访问 URL",
        "事实与推断分离",
        "完整性检查",
    ]
    for phrase in required_phrases:
        assert phrase in prompt


def test_m0_demo_suite_has_three_distinct_source_combinations() -> None:
    suite = json.loads(CASES_PATH.read_text("utf-8"))
    cases = suite["cases"]

    assert len(cases) == 3
    assert len({case["id"] for case in cases}) == 3
    assert [case["required_source_types"] for case in cases] == [
        ["mysql"],
        ["web", "mysql"],
        ["uploaded_file", "mysql"],
    ]


def test_sql_baseline_expected_values_are_frozen() -> None:
    suite = json.loads(CASES_PATH.read_text("utf-8"))
    facts = suite["cases"][0]["expected_facts"]

    assert facts["order_date_min"] == "2024-01-01"
    assert facts["order_date_max"] == "2026-06-29"
    assert facts["order_count"] == 720
    assert facts["net_revenue_cny"] == 682227320.0
    assert facts["weighted_gross_margin_pct"] == 27.91
    assert sum(facts["inventory_status_counts"].values()) == 24
