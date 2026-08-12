"""任务级模型 Token、工具调用与可选成本估算采集。"""

from __future__ import annotations

import json
import os
from collections import Counter
from contextvars import ContextVar, Token
from datetime import datetime
from pathlib import Path
from typing import Any

from app.agent.llm import get_llm_settings
from app.evaluation.results import (
    EvaluationExecutionStatus,
    PricingSnapshot,
    RuntimeMetricsArtifact,
    TokenUsage,
)


INPUT_PRICE_ENV = "DEEPSEEK_INPUT_COST_USD_PER_1M_TOKENS"
OUTPUT_PRICE_ENV = "DEEPSEEK_OUTPUT_COST_USD_PER_1M_TOKENS"


def _optional_nonnegative_float(name: str) -> float | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是非负数字") from exc
    if number < 0:
        raise ValueError(f"{name} 必须是非负数字")
    return number


def get_pricing_snapshot() -> PricingSnapshot:
    return PricingSnapshot(
        input_cost_per_million_tokens=_optional_nonnegative_float(INPUT_PRICE_ENV),
        output_cost_per_million_tokens=_optional_nonnegative_float(OUTPUT_PRICE_ENV),
    )


class RuntimeUsageTracker:
    """ContextVar 内的单任务可变累加器；不跨任务共享状态。"""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self.model_call_count = 0
        self.tool_call_counts: Counter[str] = Counter()
        self.assistant_call_counts: Counter[str] = Counter()
        self._seen_messages: set[str] = set()

    def record_model_message(self, message: Any) -> None:
        if message is None:
            return
        response_metadata = getattr(message, "response_metadata", None) or {}
        message_key = (
            getattr(message, "id", None)
            or response_metadata.get("id")
            or f"object:{id(message)}"
        )
        if message_key in self._seen_messages:
            return
        self._seen_messages.add(message_key)

        usage = getattr(message, "usage_metadata", None)
        if not usage:
            usage = response_metadata.get("token_usage") or response_metadata.get("usage")
        if not isinstance(usage, dict):
            return

        input_tokens = int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
        output_tokens = int(
            usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0
        )
        reported_total = int(usage.get("total_tokens", 0) or 0)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.total_tokens += max(reported_total, input_tokens + output_tokens)
        self.model_call_count += 1

    def record_tool(self, tool_name: str) -> None:
        self.tool_call_counts[tool_name] += 1

    def record_assistant(self, assistant_name: str) -> None:
        self.assistant_call_counts[assistant_name] += 1

    def build_artifact(
        self,
        *,
        task_id: str,
        status: EvaluationExecutionStatus,
        started_at: datetime,
        completed_at: datetime,
        duration_seconds: float,
    ) -> RuntimeMetricsArtifact:
        settings = get_llm_settings()
        pricing = get_pricing_snapshot()
        estimated_cost: float | None = None
        if pricing.configured:
            estimated_cost = round(
                self.input_tokens
                * float(pricing.input_cost_per_million_tokens)
                / 1_000_000
                + self.output_tokens
                * float(pricing.output_cost_per_million_tokens)
                / 1_000_000,
                8,
            )
        return RuntimeMetricsArtifact(
            task_id=task_id,
            status=status,
            started_at=started_at,
            completed_at=completed_at,
            duration_seconds=round(duration_seconds, 6),
            provider=str(settings["provider"]),
            model=str(settings["model"]),
            token_usage=TokenUsage(
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                total_tokens=self.total_tokens,
            ),
            model_call_count=self.model_call_count,
            tool_call_counts=dict(sorted(self.tool_call_counts.items())),
            assistant_call_counts=dict(sorted(self.assistant_call_counts.items())),
            pricing=pricing,
            estimated_cost=estimated_cost,
        )


_runtime_tracker: ContextVar[RuntimeUsageTracker | None] = ContextVar(
    "evaluation_runtime_tracker",
    default=None,
)


def start_runtime_tracking() -> tuple[RuntimeUsageTracker, Token]:
    tracker = RuntimeUsageTracker()
    return tracker, _runtime_tracker.set(tracker)


def reset_runtime_tracking(token: Token) -> None:
    _runtime_tracker.reset(token)


def record_model_message(message: Any) -> None:
    tracker = _runtime_tracker.get()
    if tracker is not None:
        tracker.record_model_message(message)


def record_tool_call(tool_name: str) -> None:
    tracker = _runtime_tracker.get()
    if tracker is not None:
        tracker.record_tool(tool_name)


def record_assistant_call(assistant_name: str) -> None:
    tracker = _runtime_tracker.get()
    if tracker is not None:
        tracker.record_assistant(assistant_name)


def write_runtime_metrics(
    session_dir: Path,
    artifact: RuntimeMetricsArtifact,
) -> Path:
    session_dir.mkdir(parents=True, exist_ok=True)
    target = session_dir / "runtime_metrics.json"
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(artifact.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target
