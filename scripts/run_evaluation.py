"""运行 M3 固定评测集，或对已保存 observations 重新评分。"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from pydantic import TypeAdapter

from app.evaluation.dataset import (
    DEFAULT_EVALUATION_DATASET,
    PROJECT_ROOT,
    evaluation_input_fingerprint,
    load_evaluation_dataset,
)
from app.evaluation.reporting import write_evaluation_artifacts
from app.evaluation.results import (
    EvaluationObservation,
    EvaluationRunConfig,
)
from app.evaluation.runner import (
    EvaluationApiClient,
    detect_available_requirements,
    run_live_evaluation,
)
from app.evaluation.scoring import build_evaluation_report


def _new_run_id() -> str:
    return "eval-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _code_version() -> str:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        return f"{commit}+dirty" if dirty else commit
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _select_cases(dataset, case_ids: list[str] | None):
    if not case_ids:
        return dataset.cases
    wanted = set(case_ids)
    selected = [case for case in dataset.cases if case.case_id in wanted]
    missing = wanted - {case.case_id for case in selected}
    if missing:
        raise ValueError(f"未知 case_id：{sorted(missing)}")
    return selected


def _load_observations(path: Path) -> list[EvaluationObservation]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("observations")
    return TypeAdapter(list[EvaluationObservation]).validate_python(payload)


def _parse_task_mapping(value: str) -> tuple[str, str]:
    case_id, separator, task_id = value.partition("=")
    if not separator or not case_id.strip() or not task_id.strip():
        raise ValueError("--collect-task 格式必须是 CASE_ID=TASK_ID")
    return case_id.strip(), task_id.strip()


def _print_case_list(dataset) -> None:
    print(
        json.dumps(
            [
                {
                    "case_id": case.case_id,
                    "title": case.title,
                    "category": case.category.value,
                    "requirements": case.requirements,
                    "source_types": [item.value for item in case.required_source_types],
                }
                for case in dataset.cases
            ],
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="运行或重算机器人行业 Agent 评测")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="通过本地 API 执行真实任务")
    mode.add_argument("--observations", type=Path, help="读取已有 observations.json 重算")
    mode.add_argument(
        "--collect-task",
        action="append",
        metavar="CASE_ID=TASK_ID",
        help="收集已提交任务，适合中断后续跑；可重复",
    )
    mode.add_argument("--list", action="store_true", help="列出评测用例但不执行")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_EVALUATION_DATASET)
    parser.add_argument("--case-id", action="append", help="只运行指定 case，可重复")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--task-timeout", type=float, default=900)
    parser.add_argument("--request-timeout", type=float, default=30)
    parser.add_argument("--poll-interval", type=float, default=2)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--provider", default="deepseek")
    parser.add_argument("--model", default="unknown")
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument(
        "--enable-requirement",
        action="append",
        default=[],
        help="手工标记环境能力可用",
    )
    parser.add_argument(
        "--disable-requirement",
        action="append",
        default=[],
        help="即使健康检查可用也跳过该依赖用例",
    )
    args = parser.parse_args()

    dataset = load_evaluation_dataset(args.dataset)
    if args.list:
        _print_case_list(dataset)
        return

    run_id = args.run_id or _new_run_id()
    started_at = datetime.now(timezone.utc)
    provider = args.provider
    model = args.model
    temperature = args.temperature

    if args.live or args.collect_task:
        client = EvaluationApiClient(
            args.api_url,
            request_timeout_seconds=args.request_timeout,
        )
        health = client.health()
        llm = health.get("llm", {})
        provider = str(llm.get("provider", provider))
        model = str(llm.get("model", model))
        temperature = llm.get("temperature", temperature)
        if args.live:
            cases = _select_cases(dataset, args.case_id)
            available = detect_available_requirements(health)
            available.update(args.enable_requirement)
            available.difference_update(args.disable_requirement)
            observations = run_live_evaluation(
                client=client,
                dataset=dataset,
                cases=cases,
                run_id=run_id,
                available_requirements=available,
                task_timeout_seconds=args.task_timeout,
                poll_interval_seconds=args.poll_interval,
            )
        else:
            case_by_id = {case.case_id: case for case in dataset.cases}
            observations = []
            for mapping in args.collect_task:
                case_id, task_id = _parse_task_mapping(mapping)
                if case_id not in case_by_id:
                    raise ValueError(f"未知 case_id：{case_id}")
                task = client.get(f"/api/tasks/{task_id}") or {}
                if task.get("status") not in {"succeeded", "failed", "cancelled"}:
                    task = client.wait_for_task(
                        task_id,
                        timeout_seconds=args.task_timeout,
                        poll_interval_seconds=args.poll_interval,
                    )
                observations.append(
                    client.collect_observation(case=case_by_id[case_id], task=task)
                )
    else:
        observations = _load_observations(args.observations)
        if args.case_id:
            selected_ids = {case.case_id for case in _select_cases(dataset, args.case_id)}
            observations = [
                item for item in observations if item.case_id in selected_ids
            ]

    completed_at = datetime.now(timezone.utc)
    config = EvaluationRunConfig(
        api_url=args.api_url if args.live or args.collect_task else None,
        provider=provider,
        model=model,
        temperature=temperature,
        dataset_fingerprint=evaluation_input_fingerprint(args.dataset),
        code_version=_code_version(),
        timeout_seconds=args.task_timeout,
    )
    report = build_evaluation_report(
        run_id=run_id,
        dataset=dataset,
        observations=observations,
        config=config,
        started_at=started_at,
        completed_at=completed_at,
    )
    output_dir = args.output_dir or PROJECT_ROOT / "outputs" / "evaluation" / run_id
    observation_path, report_path, markdown_path = write_evaluation_artifacts(
        output_dir=output_dir,
        report=report,
        observations=observations,
    )
    print(
        json.dumps(
            {
                "run_id": run_id,
                "summary": report.summary.model_dump(mode="json"),
                "observations": str(observation_path.resolve()),
                "json_report": str(report_path.resolve()),
                "markdown_report": str(markdown_path.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
