"""检查本地机器人行业 Demo 数据是否已完整导入 MySQL。"""

from mysql.connector import connect

from app.tools.db_tools import get_db_config


EXPECTED_COUNTS = {
    "robot_market_metrics": 28,
    "robot_companies": 10,
    "robot_customers": 60,
    "robot_company_financials": 18,
    "robot_products": 24,
    "robot_sales_orders": 720,
    "robot_inventory": 24,
}


def main() -> int:
    actual_counts: dict[str, int] = {}

    with connect(**get_db_config()) as connection:
        with connection.cursor() as cursor:
            for table_name in EXPECTED_COUNTS:
                cursor.execute(f"SELECT COUNT(*) FROM `{table_name}`")
                actual_counts[table_name] = int(cursor.fetchone()[0])

            cursor.execute(
                "SELECT company_id, company_name, primary_segment "
                "FROM robot_companies ORDER BY company_id LIMIT 3"
            )
            company_samples = cursor.fetchall()

    print("机器人行业 Demo 数据库检查：")
    for table_name, expected_count in EXPECTED_COUNTS.items():
        actual_count = actual_counts[table_name]
        status = "通过" if actual_count == expected_count else "失败"
        print(f"- {table_name}: {actual_count} 条（预期 {expected_count}）[{status}]")

    print("中文样例：")
    for company_id, company_name, primary_segment in company_samples:
        print(f"- {company_id} | {company_name} | {primary_segment}")

    return 0 if actual_counts == EXPECTED_COUNTS else 1


if __name__ == "__main__":
    raise SystemExit(main())
