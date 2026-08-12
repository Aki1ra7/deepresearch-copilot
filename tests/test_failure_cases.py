import json

import pytest
from pydantic import ValidationError

from app.evaluation.failure_cases import (
    FailureCaseDataset,
    load_failure_case_dataset,
    validate_failure_case_dataset,
)
from app.evaluation.failure_reporting import render_failure_case_markdown


def test_real_failure_dataset_meets_m3_5_contract():
    dataset = load_failure_case_dataset()

    assert len(dataset.cases) == 9
    assert len({case.case_id for case in dataset.cases}) == 9
    assert all(case.real_observation for case in dataset.cases)
    assert not any(case.contains_sensitive_data for case in dataset.cases)
    assert {case.status.value for case in dataset.cases} == {
        "fixed",
        "mitigated",
        "open",
    }
    assert {
        "hallucination",
        "evaluator_false_positive",
        "runtime_compatibility",
        "agent_loop",
    } <= {case.category.value for case in dataset.cases}


def test_failure_case_sources_and_regression_nodes_are_traceable():
    summary = validate_failure_case_dataset()

    assert summary.valid is True
    assert summary.case_count == 9
    assert summary.status_counts == {"fixed": 4, "mitigated": 4, "open": 1}
    assert summary.regression_test_count == 11
    assert summary.local_source_count == 9


def test_closed_failure_case_requires_resolution_date_and_regression_test():
    payload = load_failure_case_dataset().model_dump(mode="json")
    payload["cases"][0]["resolution"] = None
    payload["cases"][0]["resolved_on"] = None
    payload["cases"][0]["prevention_tests"] = []

    with pytest.raises(ValidationError, match="已修复/已缓解案例"):
        FailureCaseDataset.model_validate(payload)


def test_failure_dataset_cannot_claim_every_real_risk_is_closed():
    payload = load_failure_case_dataset().model_dump(mode="json")
    open_case = payload["cases"][-1]
    open_case["status"] = "mitigated"
    open_case["resolution"] = "仅用于验证错误的全关闭声明。"
    open_case["resolved_on"] = "2026-08-09"
    open_case["prevention_tests"] = [
        "tests/test_failure_cases.py::test_real_failure_dataset_meets_m3_5_contract"
    ]

    with pytest.raises(ValidationError, match="禁止伪造全部完美"):
        FailureCaseDataset.model_validate(payload)


def test_missing_local_evidence_is_rejected(tmp_path):
    payload = load_failure_case_dataset().model_dump(mode="json")
    payload["cases"][0]["source_references"][0]["value"] = (
        "docs/not-a-real-failure-source.md"
    )
    dataset_path = tmp_path / "failure-cases.json"
    dataset_path.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="引用文件不存在"):
        validate_failure_case_dataset(dataset_path)


def test_missing_regression_test_node_is_rejected(tmp_path):
    payload = load_failure_case_dataset().model_dump(mode="json")
    payload["cases"][0]["prevention_tests"][0] = (
        "tests/test_failure_cases.py::test_node_does_not_exist"
    )
    dataset_path = tmp_path / "failure-cases.json"
    dataset_path.write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="测试节点不存在"):
        validate_failure_case_dataset(dataset_path)


def test_markdown_report_exposes_each_case_and_open_risk():
    dataset = load_failure_case_dataset()
    markdown = render_failure_case_markdown(dataset)

    assert all(case.case_id in markdown for case in dataset.cases)
    assert "`open`" in markdown
    assert "88 条 SQL Evidence" in markdown
    assert "不能只依赖提示词" in markdown
