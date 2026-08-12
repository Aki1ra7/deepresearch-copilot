"""带 AST 校验、只读事务和资源限制的 MySQL 查询工具。"""

from __future__ import annotations

import csv
from contextlib import contextmanager
from dataclasses import dataclass
from io import StringIO
from typing import Iterator

from dotenv import load_dotenv
from langchain_core.tools import tool
from mysql.connector import Error, connect
from mysql.connector.abstracts import MySQLConnectionAbstract

from app.api.monitor import monitor
from app.evidence.capture import (
    EvidenceCaptureReport,
    capture_database_evidence,
)
from app.observability import traced_database, traced_tool
from app.storage import get_db_config
from app.tools.sql_guard import (
    SQLGuardSettings,
    SQLSecurityError,
    ValidatedSQL,
    get_sql_guard_settings,
    validate_and_rewrite_sql,
    validate_table_name,
)

load_dotenv()


@dataclass(frozen=True)
class SQLQueryResult:
    text: str
    columns: tuple[str, ...]
    returned_rows: int
    row_truncated: bool
    output_truncated: bool


@contextmanager
def _read_only_cursor(
    settings: SQLGuardSettings,
) -> Iterator[tuple[MySQLConnectionAbstract, object]]:
    """为每次工具调用创建带超时的只读事务，作为 AST 校验后的第二道防线。"""

    with connect(**get_db_config()) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SET SESSION MAX_EXECUTION_TIME = %s",
                (settings.timeout_ms,),
            )
            connection.start_transaction(readonly=True)
            try:
                yield connection, cursor
            finally:
                if connection.in_transaction:
                    connection.rollback()


def _format_csv_result(
    columns: list[str],
    rows: list[tuple],
    settings: SQLGuardSettings,
    *,
    truncated: bool,
) -> str:
    return _render_csv_result(
        columns,
        rows,
        settings,
        truncated=truncated,
    ).text


def _render_csv_result(
    columns: list[str],
    rows: list[tuple],
    settings: SQLGuardSettings,
    *,
    truncated: bool,
) -> SQLQueryResult:
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow(["" if value is None else str(value) for value in row])

    content = output.getvalue().rstrip("\n")
    output_too_long = len(content) > settings.max_output_chars
    if output_too_long:
        content = content[: settings.max_output_chars].rstrip()
    if truncated or output_too_long:
        content += (
            "\n[结果已截断：最多返回 "
            f"{settings.max_rows} 行，正文最多 {settings.max_output_chars} 个字符]"
        )
    return SQLQueryResult(
        text=content,
        columns=tuple(columns),
        returned_rows=len(rows),
        row_truncated=truncated,
        output_truncated=output_too_long,
    )


def _execute_validated_query(
    validated: ValidatedSQL,
    settings: SQLGuardSettings,
) -> SQLQueryResult:
    with _read_only_cursor(settings) as (_, cursor):
        cursor.execute(validated.sql)
        if not cursor.description:
            return SQLQueryResult(
                text="查询没有返回结果集。",
                columns=(),
                returned_rows=0,
                row_truncated=False,
                output_truncated=False,
            )

        rows = list(cursor.fetchmany(settings.max_rows + 1))
        if validated.show_kind == "TABLES":
            rows = [
                row
                for row in rows
                if row and str(row[0]).casefold() in settings.allowed_tables
            ]

        truncated = len(rows) > settings.max_rows
        rows = rows[: settings.max_rows]
        columns = [description[0] for description in cursor.description]
        return _render_csv_result(columns, rows, settings, truncated=truncated)


def _attach_evidence_status(
    result: SQLQueryResult,
    capture: EvidenceCaptureReport,
) -> str:
    if capture.skipped_reason is not None:
        return result.text

    monitor.report_evidence_capture(
        source_type=capture.source_type.value,
        status=capture.status,
        recorded_count=capture.recorded_count,
        evidence_ids=list(capture.evidence_ids),
        warnings=list(capture.warnings),
    )
    suffixes = [f"[证据ID: {item}]" for item in capture.evidence_ids]
    if capture.warnings:
        suffixes.append("[证据记录警告: " + "；".join(capture.warnings)[:500] + "]")
    if not suffixes:
        return result.text
    return result.text + "\n" + "\n".join(suffixes)


def _safe_database_error(error: Error, settings: SQLGuardSettings) -> str:
    if getattr(error, "errno", None) == 3024:
        return f"查询执行超时：已超过 {settings.timeout_ms} 毫秒限制。"
    return f"查询执行失败：{getattr(error, 'msg', str(error))}"


@tool
@traced_tool("list_sql_tables", category="database")
@traced_database("SHOW")
def list_sql_tables() -> str:
    """列出 SQL 白名单中且当前数据库实际存在的数据表。"""

    monitor.report_tool(tool_name="数据库表名查询工具：list_sql_tables", args={})
    try:
        settings = get_sql_guard_settings()
        with _read_only_cursor(settings) as (_, cursor):
            cursor.execute("SHOW TABLES")
            table_names = sorted(
                str(row[0])
                for row in cursor.fetchmany(settings.max_rows + 1)
                if row and str(row[0]).casefold() in settings.allowed_tables
            )
        if not table_names:
            return "白名单中没有当前可用的数据表。"
        return f"可用的只读数据表有：{', '.join(table_names)}"
    except ValueError as error:
        return f"数据库或 SQL 安全配置错误：{error}"
    except Error as error:
        return _safe_database_error(error, settings)


@tool
@traced_tool("get_table_data", category="database")
@traced_database("SELECT")
def get_table_data(table_name: str) -> str:
    """安全预览白名单内指定表的数据，自动限制返回行数和输出长度。"""

    monitor.report_tool(
        tool_name="数据库表数据查询工具：get_table_data",
        args={"table_name": table_name},
    )
    try:
        settings = get_sql_guard_settings()
        safe_table_name = validate_table_name(table_name, settings)
        validated = validate_and_rewrite_sql(
            f"SELECT * FROM `{safe_table_name}` LIMIT {settings.max_rows}",
            settings,
        )
        result = _execute_validated_query(validated, settings)
        capture = capture_database_evidence(
            tool_name="get_table_data",
            requested_query=f"预览数据表 {table_name}",
            actual_query=validated.sql,
            result_text=result.text,
            referenced_tables=validated.referenced_tables,
            statement_type=validated.statement_type,
            returned_rows=result.returned_rows,
            row_truncated=result.row_truncated,
            output_truncated=result.output_truncated,
            limit_rewritten=validated.limit_rewritten,
        )
        return _attach_evidence_status(result, capture)
    except SQLSecurityError as error:
        return f"SQL 安全策略拒绝：{error}"
    except ValueError as error:
        return f"数据库或 SQL 安全配置错误：{error}"
    except Error as error:
        return _safe_database_error(error, settings)


@tool
@traced_tool("execute_sql_query", category="database")
@traced_database("SELECT")
def execute_sql_query(query: str) -> str:
    """执行单条只读 SELECT/SHOW；写操作、跨库、多语句和超量查询会被阻断。"""

    monitor.report_tool(
        tool_name="数据库表数据查询工具：execute_sql_query",
        args={"query": query},
    )
    try:
        settings = get_sql_guard_settings()
        validated = validate_and_rewrite_sql(query, settings)
        result = _execute_validated_query(validated, settings)
        capture = capture_database_evidence(
            tool_name="execute_sql_query",
            requested_query=query,
            actual_query=validated.sql,
            result_text=result.text,
            referenced_tables=validated.referenced_tables,
            statement_type=validated.statement_type,
            returned_rows=result.returned_rows,
            row_truncated=result.row_truncated,
            output_truncated=result.output_truncated,
            limit_rewritten=validated.limit_rewritten,
        )
        return _attach_evidence_status(result, capture)
    except SQLSecurityError as error:
        return f"SQL 安全策略拒绝：{error}"
    except ValueError as error:
        return f"数据库或 SQL 安全配置错误：{error}"
    except Error as error:
        return _safe_database_error(error, settings)


if __name__ == "__main__":
    print(
        execute_sql_query.invoke(
            {
                "query": (
                    "SELECT product_id, product_name, product_type "
                    "FROM robot_products ORDER BY product_id"
                )
            }
        )
    )
