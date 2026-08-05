"""M1-1 任务状态机的合法与非法转换测试。"""

import pytest

from app.tasking.models import (
    InvalidTaskTransitionError,
    TaskStatus,
    ensure_transition_allowed,
)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TaskStatus.QUEUED, TaskStatus.RUNNING),
        (TaskStatus.QUEUED, TaskStatus.CANCELLED),
        (TaskStatus.QUEUED, TaskStatus.FAILED),
        (TaskStatus.RUNNING, TaskStatus.SUCCEEDED),
        (TaskStatus.RUNNING, TaskStatus.FAILED),
        (TaskStatus.RUNNING, TaskStatus.CANCELLED),
        (TaskStatus.SUCCEEDED, TaskStatus.SUCCEEDED),
    ],
)
def test_allowed_and_idempotent_transitions(
    current: TaskStatus,
    target: TaskStatus,
) -> None:
    ensure_transition_allowed(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TaskStatus.RUNNING, TaskStatus.QUEUED),
        (TaskStatus.SUCCEEDED, TaskStatus.RUNNING),
        (TaskStatus.SUCCEEDED, TaskStatus.FAILED),
        (TaskStatus.FAILED, TaskStatus.RUNNING),
        (TaskStatus.CANCELLED, TaskStatus.RUNNING),
    ],
)
def test_terminal_or_backward_transitions_are_rejected(
    current: TaskStatus,
    target: TaskStatus,
) -> None:
    with pytest.raises(InvalidTaskTransitionError):
        ensure_transition_allowed(current, target)
