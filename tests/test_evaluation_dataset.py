import csv
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.evaluation.dataset import (
    DEFAULT_EVALUATION_DATASET,
    evaluation_input_fingerprint,
    load_evaluation_dataset,
    validate_evaluation_dataset,
)
from app.evaluation.models import (
    EvaluationCategory,
    EvaluationDataset,
    ExpectedBehavior,
)
from app.evidence.models import EvidenceSourceType


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CSV_ROOT = PROJECT_ROOT / "data" / "robotics_demo" / "structured"


def _read_csv(table_name: str) -> list[dict[str, str]]:
    with (CSV_ROOT / f"{table_name}.csv").open(
        encoding="utf-8-sig", newline=""
    ) as csv_file:
        return list(csv.DictReader(csv_file))


def _fact_value(case_id: str, fact_id: str):
    dataset = load_evaluation_dataset()
    case = next(item for item in dataset.cases if item.case_id == case_id)
    return next(item.expected for item in case.key_facts if item.fact_id == fact_id)


def test_fixed_evaluation_dataset_meets_m3_1_coverage_contract():
    dataset = load_evaluation_dataset()

    assert len(dataset.cases) == 30
    assert len({case.case_id for case in dataset.cases}) == 30
    assert set(case.category for case in dataset.cases) == set(EvaluationCategory)
    assert {
        source_type
        for case in dataset.cases
        for source_type in case.required_source_types
    } == set(EvidenceSourceType)
    assert {case.expected_behavior for case in dataset.cases} == set(ExpectedBehavior)
    assert dataset.contains_personal_data is False


def test_evaluation_input_fingerprint_is_stable_and_sha256():
    first = evaluation_input_fingerprint()
    second = evaluation_input_fingerprint()

    assert first == second
    assert len(first) == 64
    assert set(first) <= set("0123456789abcdef")


def test_each_case_has_key_facts_rules_and_a_valid_scoring_profile():
    dataset = load_evaluation_dataset()

    for case in dataset.cases:
        assert case.key_facts
        assert case.report_rules
        assert case.scoring_profile in dataset.scoring_profiles
        assert sum(
            dataset.scoring_profiles[case.scoring_profile]
            .weights.model_dump()
            .values()
        ) == 100


def test_fixture_paths_exist_and_stay_inside_project():
    summary = validate_evaluation_dataset(DEFAULT_EVALUATION_DATASET)

    assert summary.valid is True
    assert summary.fixture_count == 8
    assert summary.category_counts == {
        "attachment": 4,
        "knowledge_base": 3,
        "mixed": 2,
        "refusal": 4,
        "sql": 12,
        "web": 5,
    }


def test_unknown_scoring_profile_is_rejected():
    payload = load_evaluation_dataset().model_dump(mode="json")
    payload["cases"][0]["scoring_profile"] = "missing"

    with pytest.raises(ValidationError, match="不存在的 scoring_profile"):
        EvaluationDataset.model_validate(payload)


def test_sql_overall_expected_facts_match_seed_csv():
    orders = _read_csv("robot_sales_orders")
    revenue = sum(Decimal(row["net_revenue_cny"]) for row in orders)
    profit = sum(Decimal(row["gross_profit_cny"]) for row in orders)

    assert min(row["order_date"] for row in orders) == _fact_value(
        "M3-SQL-001", "order_date_min"
    )
    assert max(row["order_date"] for row in orders) == _fact_value(
        "M3-SQL-001", "order_date_max"
    )
    assert len(orders) == _fact_value("M3-SQL-001", "order_count")
    assert float(revenue) == _fact_value("M3-SQL-001", "net_revenue_cny")
    assert round(float(profit / revenue * 100), 2) == _fact_value(
        "M3-SQL-001", "weighted_margin_pct"
    )


def test_sql_region_and_inventory_expected_facts_match_seed_csv():
    orders = _read_csv("robot_sales_orders")
    revenue_by_region: Counter[str] = Counter()
    for row in orders:
        revenue_by_region[row["sales_region"]] += Decimal(row["net_revenue_cny"])
    ranked_regions = revenue_by_region.most_common()

    inventory = _read_csv("robot_inventory")
    inventory_counts = Counter(row["inventory_status"] for row in inventory)
    shortage_ids = {
        row["product_id"]
        for row in inventory
        if row["inventory_status"] == "缺货"
    }

    assert ranked_regions[0][0] == _fact_value("M3-SQL-002", "top_region")
    assert float(ranked_regions[0][1]) == _fact_value(
        "M3-SQL-002", "top_region_revenue"
    )
    assert inventory_counts["正常"] == _fact_value("M3-SQL-005", "normal_count")
    assert inventory_counts["积压"] == _fact_value(
        "M3-SQL-005", "overstock_count"
    )
    assert inventory_counts["缺货"] == _fact_value(
        "M3-SQL-005", "shortage_count"
    )
    assert shortage_ids == set(
        _fact_value("M3-SQL-006", "shortage_product_ids")
    )


def test_public_web_expected_facts_match_non_synthetic_anchors():
    public_metrics = {
        row["metric_id"]: row
        for row in _read_csv("robot_market_metrics")
        if row["is_synthetic"] == "false"
    }

    assert len(public_metrics) == 4
    assert float(public_metrics["MET001"]["metric_value"]) == _fact_value(
        "M3-WEB-013", "industrial_robot_output"
    )
    assert float(public_metrics["MET002"]["metric_value"]) == _fact_value(
        "M3-WEB-014", "global_installations"
    )
    assert float(public_metrics["MET003"]["metric_value"]) == _fact_value(
        "M3-WEB-015", "china_installations"
    )
    assert float(public_metrics["MET004"]["metric_value"]) == _fact_value(
        "M3-WEB-016", "asia_share_pct"
    )
