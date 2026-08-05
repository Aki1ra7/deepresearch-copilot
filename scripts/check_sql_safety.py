"""对本地 MySQL 执行安全查询，并验证典型恶意 SQL 在连接层之前被拒绝。"""

from app.tools.db_tools import execute_sql_query, list_sql_tables


BLOCKED_QUERIES = {
    "write": "DELETE FROM robot_sales_orders",
    "multiple": "SELECT 1; DELETE FROM robot_sales_orders",
    "cross_database": "SELECT * FROM information_schema.tables",
    "non_whitelist": "SELECT * FROM drugs",
    "dangerous_function": "SELECT SLEEP(2)",
    "locking": "SELECT * FROM robot_products FOR UPDATE",
}


def main() -> None:
    tables = list_sql_tables.invoke({})
    if "robot_sales_orders" not in tables or "drugs" in tables:
        raise RuntimeError(f"表白名单未正确生效：{tables}")

    safe_result = execute_sql_query.invoke(
        {"query": "SELECT COUNT(*) AS order_count FROM robot_sales_orders"}
    )
    if "720" not in safe_result:
        raise RuntimeError(f"安全查询结果不符合预期：{safe_result}")

    for case_name, query in BLOCKED_QUERIES.items():
        result = execute_sql_query.invoke({"query": query})
        if not result.startswith("SQL 安全策略拒绝："):
            raise RuntimeError(f"危险查询未被阻断：{case_name} -> {result}")
        print(f"blocked={case_name}")

    print("safe_select=OK")
    print("table_whitelist=OK")
    print("sql_security=OK")


if __name__ == "__main__":
    main()
