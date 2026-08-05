"""研究任务状态、合法状态转换和持久化数据模型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = frozenset(
    {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED}
)

ALLOWED_TRANSITIONS = {
    TaskStatus.QUEUED: frozenset(
        {TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.RUNNING: frozenset(
        {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.SUCCEEDED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.CANCELLED: frozenset(),
}


class TaskRepositoryError(RuntimeError):
    """任务持久化不可用或数据库操作失败。"""


class TaskNotFoundError(TaskRepositoryError):
    """指定任务不存在。"""


class InvalidTaskTransitionError(TaskRepositoryError):
    """任务状态转换不符合状态机。"""


def ensure_transition_allowed(current: TaskStatus, target: TaskStatus) -> None:
    """校验状态转换；相同状态视为幂等操作。"""

    if current == target:
        return
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTaskTransitionError(
            f"不允许任务从 {current.value} 转换为 {target.value}。"
        )


@dataclass(frozen=True)
class ResearchTask:
    task_id: str
    thread_id: str
    query_text: str
    status: TaskStatus
    output_dir: str | None
    result_text: str | None
    error_code: str | None
    error_message: str | None
    cancellation_requested_at: datetime | None
    queued_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class NewArtifact:
    relative_path: str
    name: str
    media_type: str | None
    size_bytes: int
    modified_at: datetime


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: int
    task_id: str
    relative_path: str
    name: str
    media_type: str | None
    size_bytes: int
    modified_at: datetime
    created_at: datetime
