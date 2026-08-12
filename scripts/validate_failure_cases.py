"""校验 M3-5 真实失败案例集，并可生成版本化 Markdown 复盘。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.evaluation.dataset import PROJECT_ROOT
from app.evaluation.failure_cases import (
    DEFAULT_FAILURE_CASE_DATASET,
    load_failure_case_dataset,
    validate_failure_case_dataset,
)
from app.evaluation.failure_reporting import write_failure_case_markdown


DEFAULT_FAILURE_CASE_REPORT = (
    PROJECT_ROOT / "docs" / "M3-5-幻觉误判与失败案例复盘.md"
)


def main() -> None:
    parser = argparse.ArgumentParser(description="验证 M3-5 真实失败案例集")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_FAILURE_CASE_DATASET,
        help="失败案例集 JSON 路径",
    )
    parser.add_argument(
        "--write-markdown",
        nargs="?",
        const=DEFAULT_FAILURE_CASE_REPORT,
        type=Path,
        metavar="PATH",
        help="校验成功后生成复盘文档；不传 PATH 时写入默认 docs 路径",
    )
    args = parser.parse_args()

    summary = validate_failure_case_dataset(args.dataset)
    output = summary.model_dump(mode="json")
    if args.write_markdown:
        dataset = load_failure_case_dataset(args.dataset)
        report_path = write_failure_case_markdown(args.write_markdown, dataset)
        output["markdown_report"] = str(report_path.resolve())
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print(f"失败案例集校验失败：{error}", file=sys.stderr)
        raise SystemExit(2) from error
