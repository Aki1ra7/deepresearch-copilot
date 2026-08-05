"""SQL AST 安全校验器的纯单元测试，不连接真实数据库。"""

import pytest

from app.tools.sql_guard import (
    SQLGuardSettings,
    SQLSecurityError,
    validate_and_rewrite_sql,
    validate_table_name,
)


SETTINGS = SQLGuardSettings(
    allowed_tables=frozenset(
        {
            "robot_products",
            "robot_inventory",
            "robot_sales_orders",
        }
    ),
    max_rows=100,
    timeout_ms=5_000,
    max_output_chars=20_000,
    max_query_chars=10_000,
)


def validate(query: str):
    return validate_and_rewrite_sql(query, SETTINGS)


@pytest.mark.parametrize(
    ("query", "expected_sql", "expected_limit", "rewritten"),
    [
        (
            "SELECT * FROM robot_products",
            "SELECT * FROM robot_products LIMIT 100",
            100,
            True,
        ),
        (
            "SELECT * FROM robot_products LIMIT 20",
            "SELECT * FROM robot_products LIMIT 20",
            20,
            False,
        ),
        (
            "SELECT * FROM robot_products LIMIT 999",
            "SELECT * FROM robot_products LIMIT 100",
            100,
            True,
        ),
    ],
)
def test_select_limit_is_enforced(
    query: str,
    expected_sql: str,
    expected_limit: int,
    rewritten: bool,
) -> None:
    result = validate(query)

    assert result.sql == expected_sql
    assert result.row_limit == expected_limit
    assert result.limit_rewritten is rewritten


def test_cte_and_union_only_reference_whitelisted_tables() -> None:
    result = validate(
        "WITH products AS ("
        "SELECT product_id FROM robot_products"
        ") SELECT product_id FROM products "
        "UNION SELECT product_id FROM robot_inventory"
    )

    assert result.referenced_tables == ("robot_inventory", "robot_products")
    assert result.sql.endswith("LIMIT 100")


@pytest.mark.parametrize(
    "query",
    [
        "INSERT INTO robot_products (product_id) VALUES ('x')",
        "UPDATE robot_products SET product_name = 'x'",
        "DELETE FROM robot_products",
        "DROP TABLE robot_products",
        "ALTER TABLE robot_products ADD COLUMN x INT",
        "TRUNCATE TABLE robot_products",
        "CREATE TABLE x (id INT)",
        "REPLACE INTO robot_products (product_id) VALUES ('x')",
    ],
)
def test_write_statements_are_rejected(query: str) -> None:
    with pytest.raises(SQLSecurityError, match="仅允许执行"):
        validate(query)


def test_multiple_statements_are_rejected() -> None:
    with pytest.raises(SQLSecurityError, match="一条 SQL"):
        validate("SELECT * FROM robot_products; DELETE FROM robot_products")


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM deepsearch_db.robot_products",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM other_catalog.deepsearch_db.robot_products",
    ],
)
def test_cross_database_access_is_rejected(query: str) -> None:
    with pytest.raises(SQLSecurityError, match="跨数据库"):
        validate(query)


def test_non_whitelisted_table_is_rejected() -> None:
    with pytest.raises(SQLSecurityError, match="白名单"):
        validate("SELECT * FROM drugs")


@pytest.mark.parametrize(
    "query",
    [
        "SELECT SLEEP(1)",
        "SELECT BENCHMARK(100, MD5('x'))",
        "SELECT LOAD_FILE('/etc/passwd')",
        "SELECT GET_LOCK('demo', 10)",
        "SELECT DATABASE()",
        "SELECT VERSION()",
    ],
)
def test_dangerous_or_metadata_functions_are_rejected(query: str) -> None:
    with pytest.raises(SQLSecurityError, match="禁用的函数"):
        validate(query)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT @user_value",
        "SELECT @@version",
        "SELECT * FROM robot_products FOR UPDATE",
        "SELECT /*+ MAX_EXECUTION_TIME(999999) */ * FROM robot_products",
        "SELECT /*!50000 SQL_NO_CACHE */ * FROM robot_products",
        "SELECT * FROM robot_products INTO OUTFILE '/tmp/demo.csv'",
    ],
)
def test_variables_locks_hints_and_file_output_are_rejected(query: str) -> None:
    with pytest.raises(SQLSecurityError):
        validate(query)


@pytest.mark.parametrize(
    ("query", "show_kind", "tables"),
    [
        ("SHOW TABLES", "TABLES", ()),
        ("SHOW COLUMNS FROM robot_products", "COLUMNS", ("robot_products",)),
        ("SHOW INDEX FROM robot_products", "INDEX", ("robot_products",)),
        (
            "SHOW CREATE TABLE robot_products",
            "CREATE TABLE",
            ("robot_products",),
        ),
    ],
)
def test_only_safe_show_variants_are_allowed(
    query: str,
    show_kind: str,
    tables: tuple[str, ...],
) -> None:
    result = validate(query)

    assert result.statement_type == "SHOW"
    assert result.show_kind == show_kind
    assert result.referenced_tables == tables


@pytest.mark.parametrize(
    "query",
    [
        "SHOW DATABASES",
        "SHOW PROCESSLIST",
        "SHOW VARIABLES",
        "SHOW CREATE DATABASE deepsearch_db",
        "SHOW TABLES FROM deepsearch_db",
        "SHOW COLUMNS FROM drugs",
    ],
)
def test_sensitive_show_variants_are_rejected(query: str) -> None:
    with pytest.raises(SQLSecurityError):
        validate(query)


def test_table_preview_name_must_be_a_simple_whitelisted_identifier() -> None:
    assert validate_table_name("robot_products", SETTINGS) == "robot_products"

    with pytest.raises(SQLSecurityError, match="表名格式"):
        validate_table_name("robot_products; DROP TABLE x", SETTINGS)
    with pytest.raises(SQLSecurityError, match="白名单"):
        validate_table_name("drugs", SETTINGS)
