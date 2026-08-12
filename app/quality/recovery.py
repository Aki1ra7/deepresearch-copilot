"""一次补检索期间的工具调用硬预算。"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Iterator


class RecoveryBudgetExceeded(RuntimeError):
    """补检索尝试超过允许的工具调用次数。"""


class RecoveryToolNotAllowed(RuntimeError):
    """补检索阶段试图调用非只读检索工具。"""


RECOVERY_READ_TOOL_NAMES = frozenset(
    {
        "数据库表名查询工具：list_sql_tables",
        "数据库表数据查询工具：get_table_data",
        "数据库表数据查询工具：execute_sql_query",
        "网络搜索工具",
        "文件内容读取工具",
        "ragflow聊天助手列表查询工具：get_assistant_list",
        "ragflow提问助手工具：create_ask_delete",
    }
)


@dataclass
class RecoveryToolBudget:
    max_tool_calls: int
    used_tool_calls: int = 0

    def consume(self, tool_name: str) -> None:
        if self.used_tool_calls >= self.max_tool_calls:
            raise RecoveryBudgetExceeded(
                f"补检索工具调用已达到上限 {self.max_tool_calls}，"
                f"已阻止继续调用：{tool_name}"
            )
        self.used_tool_calls += 1


_recovery_budget: ContextVar[RecoveryToolBudget | None] = ContextVar(
    "quality_recovery_tool_budget",
    default=None,
)


@contextmanager
def recovery_tool_budget(max_tool_calls: int) -> Iterator[RecoveryToolBudget]:
    if not 1 <= max_tool_calls <= 20:
        raise ValueError("max_tool_calls 必须在 1 到 20 之间")
    budget = RecoveryToolBudget(max_tool_calls=max_tool_calls)
    token: Token = _recovery_budget.set(budget)
    try:
        yield budget
    finally:
        _recovery_budget.reset(token)


def enforce_recovery_tool_budget(tool_name: str) -> None:
    budget = _recovery_budget.get()
    if budget is not None:
        if tool_name not in RECOVERY_READ_TOOL_NAMES:
            raise RecoveryToolNotAllowed(
                f"补检索阶段只允许只读检索工具，已阻止：{tool_name}"
            )
        budget.consume(tool_name)
