"""评测集加载、跨文件校验和统计摘要。"""

from __future__ import annotations

import json
from hashlib import sha256
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from app.evaluation.models import EvaluationDataset


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EVALUATION_DATASET = (
    PROJECT_ROOT / "data" / "robotics_demo" / "evaluation" / "research_eval_v1.json"
)


class EvaluationDatasetValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    version: str
    case_count: int
    category_counts: dict[str, int]
    source_type_counts: dict[str, int]
    behavior_counts: dict[str, int]
    fixture_count: int
    valid: bool


def load_evaluation_dataset(
    path: Path = DEFAULT_EVALUATION_DATASET,
) -> EvaluationDataset:
    """以 UTF-8 读取并执行 Pydantic 强校验。"""

    payload = json.loads(path.read_text(encoding="utf-8"))
    return EvaluationDataset.model_validate(payload)


def evaluation_input_fingerprint(
    path: Path = DEFAULT_EVALUATION_DATASET,
) -> str:
    """计算评测集、附件 fixture 和固定 SQL 种子数据的内容指纹。"""

    dataset = load_evaluation_dataset(path)
    input_paths = {path.resolve()}
    input_paths.update(
        _resolve_project_path(fixture.path) for fixture in dataset.fixtures.values()
    )
    input_paths.update(
        item.resolve()
        for item in (PROJECT_ROOT / "data" / "robotics_demo" / "structured").glob(
            "*.csv"
        )
    )
    sql_seed = PROJECT_ROOT / "data" / "robotics_demo" / "mysql" / "robotics_demo.sql"
    if sql_seed.is_file():
        input_paths.add(sql_seed.resolve())

    digest = sha256()
    for input_path in sorted(input_paths, key=lambda item: item.as_posix()):
        if not input_path.is_file():
            raise ValueError(f"评测输入文件不存在: {input_path}")
        try:
            relative_path = input_path.relative_to(PROJECT_ROOT.resolve()).as_posix()
        except ValueError as exc:
            raise ValueError(f"评测输入不能越过项目根目录: {input_path}") from exc
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(input_path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _resolve_project_path(relative_path: str) -> Path:
    candidate = (PROJECT_ROOT / relative_path).resolve()
    try:
        candidate.relative_to(PROJECT_ROOT.resolve())
    except ValueError as exc:
        raise ValueError(f"评测 fixture 不能越过项目根目录: {relative_path}") from exc
    return candidate


def validate_evaluation_dataset(
    path: Path = DEFAULT_EVALUATION_DATASET,
) -> EvaluationDatasetValidation:
    """校验结构、fixture 可用性，并返回适合 CI 消费的摘要。"""

    dataset = load_evaluation_dataset(path)
    missing_paths: list[str] = []
    for fixture in dataset.fixtures.values():
        fixture_path = _resolve_project_path(fixture.path)
        if not fixture_path.is_file():
            missing_paths.append(fixture.path)
    if missing_paths:
        raise ValueError(f"评测 fixture 文件不存在: {sorted(missing_paths)}")

    return EvaluationDatasetValidation(
        dataset_id=dataset.dataset_id,
        version=dataset.version,
        case_count=len(dataset.cases),
        category_counts=dict(
            sorted(Counter(case.category.value for case in dataset.cases).items())
        ),
        source_type_counts=dict(
            sorted(
                Counter(
                    source_type.value
                    for case in dataset.cases
                    for source_type in case.required_source_types
                ).items()
            )
        ),
        behavior_counts=dict(
            sorted(
                Counter(case.expected_behavior.value for case in dataset.cases).items()
            )
        ),
        fixture_count=len(dataset.fixtures),
        valid=True,
    )
