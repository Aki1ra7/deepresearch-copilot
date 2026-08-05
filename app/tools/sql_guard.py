"""MySQL 查询安全策略：AST 校验、表白名单和资源上限。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


DEFAULT_ALLOWED_TABLES = frozenset(
    {
        "robot_market_metrics",
        "robot_companies",
        "robot_customers",
        "robot_company_financials",
        "robot_products",
        "robot_sales_orders",
        "robot_inventory",
    }
)

DANGEROUS_FUNCTIONS = frozenset(
    {
        "BENCHMARK",
        "CONNECTION_ID",
        "CURRENT_SCHEMA",
        "CURRENT_USER",
        "CURRENT_VERSION",
        "DATABASE",
        "GET_LOCK",
        "IS_FREE_LOCK",
        "IS_USED_LOCK",
        "LOAD_FILE",
        "MASTER_POS_WAIT",
        "RELEASE_LOCK",
        "SCHEMA",
        "SESSION_USER",
        "SLEEP",
        "SYSTEM_USER",
        "USER",
        "VERSION",
    }
)

IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
EXECUTABLE_COMMENT_PATTERN = re.compile(r"/\*!", re.IGNORECASE)
OUTFILE_PATTERN = re.compile(r"\b(?:OUTFILE|DUMPFILE)\b", re.IGNORECASE)


class SQLSecurityError(ValueError):
    """SQL 未通过安全策略时抛出，不应继续连接数据库。"""


@dataclass(frozen=True)
class SQLGuardSettings:
    """SQL 安全配置，所有数值都设置硬上限以防环境变量误配。"""

    allowed_tables: frozenset[str]
    max_rows: int = 100
    timeout_ms: int = 5_000
    max_output_chars: int = 20_000
    max_query_chars: int = 10_000


@dataclass(frozen=True)
class ValidatedSQL:
    """经过校验、可交给 MySQL 执行的只读语句。"""

    sql: str
    statement_type: str
    referenced_tables: tuple[str, ...]
    row_limit: int | None
    limit_rewritten: bool
    show_kind: str | None = None


def _read_bounded_int(
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是整数。") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 到 {maximum} 之间。")
    return value


def get_sql_guard_settings() -> SQLGuardSettings:
    """从环境变量构建安全配置；默认只开放机器人 Demo 的 7 张表。"""

    raw_tables = os.getenv("SQL_ALLOWED_TABLES", "")
    allowed_tables = frozenset(
        table.strip().casefold() for table in raw_tables.split(",") if table.strip()
    )
    if not allowed_tables:
        allowed_tables = DEFAULT_ALLOWED_TABLES
    invalid_tables = sorted(
        table for table in allowed_tables if not IDENTIFIER_PATTERN.fullmatch(table)
    )
    if invalid_tables:
        raise ValueError(
            "SQL_ALLOWED_TABLES 包含非法表名：" + ", ".join(invalid_tables)
        )

    return SQLGuardSettings(
        allowed_tables=allowed_tables,
        max_rows=_read_bounded_int(
            "SQL_MAX_ROWS", 100, minimum=1, maximum=1_000
        ),
        timeout_ms=_read_bounded_int(
            "SQL_TIMEOUT_MS", 5_000, minimum=100, maximum=60_000
        ),
        max_output_chars=_read_bounded_int(
            "SQL_MAX_OUTPUT_CHARS", 20_000, minimum=1_000, maximum=1_000_000
        ),
        max_query_chars=_read_bounded_int(
            "SQL_MAX_QUERY_CHARS", 10_000, minimum=100, maximum=100_000
        ),
    )


def validate_table_name(
    table_name: str,
    settings: SQLGuardSettings | None = None,
) -> str:
    """校验单表预览工具的表名，并返回规范化后的白名单表名。"""

    active_settings = settings or get_sql_guard_settings()
    if not isinstance(table_name, str) or not IDENTIFIER_PATTERN.fullmatch(table_name):
        raise SQLSecurityError("表名格式非法。")

    normalized = table_name.casefold()
    if normalized not in active_settings.allowed_tables:
        raise SQLSecurityError(f"数据表 {table_name} 不在允许访问的白名单中。")
    return normalized


def _function_name(function: exp.Func) -> str:
    if isinstance(function, exp.Anonymous):
        return str(function.this).upper()
    return function.sql_name().upper()


def _validate_ast_nodes(expression: exp.Expression) -> None:
    blocked_node_types = (
        exp.DML,
        exp.DDL,
        exp.Command,
        exp.Transaction,
        exp.Use,
        exp.Set,
        exp.Grant,
        exp.Revoke,
        exp.Lock,
        exp.Into,
        exp.Hint,
    )
    if any(isinstance(node, blocked_node_types) for node in expression.walk()):
        raise SQLSecurityError("查询包含写操作、锁、会话命令或优化器提示。")

    if any(
        isinstance(node, (exp.Parameter, exp.SessionParameter))
        for node in expression.walk()
    ):
        raise SQLSecurityError("查询不允许访问会话变量或使用动态参数。")

    dangerous_functions = sorted(
        {
            _function_name(function)
            for function in expression.find_all(exp.Func)
            if _function_name(function) in DANGEROUS_FUNCTIONS
        }
    )
    if dangerous_functions:
        raise SQLSecurityError(
            "查询包含被禁用的函数：" + ", ".join(dangerous_functions)
        )


def _validate_tables(
    expression: exp.Expression,
    settings: SQLGuardSettings,
) -> tuple[str, ...]:
    cte_names = {
        cte.alias_or_name.casefold()
        for cte in expression.find_all(exp.CTE)
        if cte.alias_or_name
    }
    referenced_tables: set[str] = set()

    for table in expression.find_all(exp.Table):
        if table.db or table.catalog:
            raise SQLSecurityError("禁止跨数据库或跨 catalog 查询。")

        table_name = table.name.casefold()
        if table_name in cte_names:
            continue
        if table_name not in settings.allowed_tables:
            raise SQLSecurityError(f"数据表 {table.name} 不在允许访问的白名单中。")
        referenced_tables.add(table_name)

    return tuple(sorted(referenced_tables))


def _apply_row_limit(
    expression: exp.Query,
    settings: SQLGuardSettings,
) -> tuple[int, bool]:
    limit = expression.args.get("limit")
    if limit is None:
        expression.limit(settings.max_rows, copy=False)
        return settings.max_rows, True

    limit_expression = limit.expression
    if not isinstance(limit_expression, exp.Literal) or limit_expression.is_string:
        raise SQLSecurityError("LIMIT 必须是非负整数常量。")
    try:
        requested_limit = int(limit_expression.this)
    except (TypeError, ValueError) as exc:
        raise SQLSecurityError("LIMIT 必须是非负整数常量。") from exc
    if requested_limit < 0:
        raise SQLSecurityError("LIMIT 不能为负数。")

    if requested_limit > settings.max_rows:
        expression.limit(settings.max_rows, copy=False)
        return settings.max_rows, True
    return requested_limit, False


def _validate_show(
    expression: exp.Show,
    settings: SQLGuardSettings,
) -> tuple[str, tuple[str, ...]]:
    show_kind = str(expression.args.get("this", "")).upper()
    allowed_show_kinds = {"TABLES", "COLUMNS", "INDEX", "CREATE TABLE"}
    if show_kind not in allowed_show_kinds:
        raise SQLSecurityError(
            "仅允许 SHOW TABLES、SHOW COLUMNS、SHOW INDEX 和 SHOW CREATE TABLE。"
        )
    if expression.args.get("db"):
        raise SQLSecurityError("SHOW 不允许指定其他数据库。")
    if expression.args.get("into_outfile"):
        raise SQLSecurityError("SHOW 不允许写入文件。")

    if show_kind == "TABLES":
        return show_kind, ()

    target = expression.args.get("target")
    if not isinstance(target, exp.Identifier):
        raise SQLSecurityError("SHOW 必须指定白名单中的数据表。")
    table_name = validate_table_name(target.name, settings)
    return show_kind, (table_name,)


def validate_and_rewrite_sql(
    query: str,
    settings: SQLGuardSettings | None = None,
) -> ValidatedSQL:
    """解析 MySQL SQL，只放行安全的单条 SELECT/SHOW 并强制限制行数。"""

    active_settings = settings or get_sql_guard_settings()
    if not isinstance(query, str) or not query.strip():
        raise SQLSecurityError("SQL 不能为空。")
    if len(query) > active_settings.max_query_chars:
        raise SQLSecurityError(
            f"SQL 长度超过 {active_settings.max_query_chars} 个字符。"
        )
    if EXECUTABLE_COMMENT_PATTERN.search(query):
        raise SQLSecurityError("不允许 MySQL 可执行注释。")
    if OUTFILE_PATTERN.search(query):
        raise SQLSecurityError("不允许将查询结果写入服务器文件。")

    try:
        statements = [
            statement
            for statement in sqlglot.parse(query, read="mysql")
            if statement is not None
        ]
    except ParseError as exc:
        raise SQLSecurityError("SQL 语法无法解析。") from exc

    if len(statements) != 1:
        raise SQLSecurityError("每次只能执行一条 SQL 语句。")
    expression = statements[0]

    if isinstance(expression, exp.Show):
        show_kind, referenced_tables = _validate_show(expression, active_settings)
        return ValidatedSQL(
            sql=expression.sql(dialect="mysql"),
            statement_type="SHOW",
            referenced_tables=referenced_tables,
            row_limit=None,
            limit_rewritten=False,
            show_kind=show_kind,
        )

    if not isinstance(expression, exp.Query):
        raise SQLSecurityError("仅允许执行 SELECT 或受限的 SHOW 查询。")

    _validate_ast_nodes(expression)
    referenced_tables = _validate_tables(expression, active_settings)
    row_limit, limit_rewritten = _apply_row_limit(expression, active_settings)

    return ValidatedSQL(
        sql=expression.sql(dialect="mysql"),
        statement_type="SELECT",
        referenced_tables=referenced_tables,
        row_limit=row_limit,
        limit_rewritten=limit_rewritten,
    )
