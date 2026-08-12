"""验证 M3 评测数据集；失败时以非零退出码终止 CI。"""

from __future__ import annotations

import argparse
from pathlib import Path

from app.evaluation.dataset import (
    DEFAULT_EVALUATION_DATASET,
    validate_evaluation_dataset,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="验证机器人调研评测集")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_EVALUATION_DATASET,
        help="评测集 JSON 路径",
    )
    args = parser.parse_args()
    summary = validate_evaluation_dataset(args.dataset)
    print(summary.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
