import csv
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = PROJECT_ROOT / "data" / "robotics_demo"
CSV_ROOT = DATA_ROOT / "structured"


EXPECTED_ROW_COUNTS = {
    "robot_market_metrics": 28,
    "robot_companies": 10,
    "robot_customers": 60,
    "robot_company_financials": 18,
    "robot_products": 24,
    "robot_sales_orders": 720,
    "robot_inventory": 24,
}


def read_csv(table_name: str) -> list[dict[str, str]]:
    csv_path = CSV_ROOT / f"{table_name}.csv"
    with csv_path.open(encoding="utf-8-sig", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def test_manifest_and_csv_row_counts_are_consistent():
    manifest = json.loads((DATA_ROOT / "dataset_manifest.json").read_text("utf-8"))

    assert manifest["row_counts"] == EXPECTED_ROW_COUNTS
    for table_name, expected_count in EXPECTED_ROW_COUNTS.items():
        assert len(read_csv(table_name)) == expected_count


def test_primary_keys_and_foreign_keys_are_complete():
    companies = read_csv("robot_companies")
    customers = read_csv("robot_customers")
    products = read_csv("robot_products")
    financials = read_csv("robot_company_financials")
    orders = read_csv("robot_sales_orders")
    inventory = read_csv("robot_inventory")

    company_ids = {row["company_id"] for row in companies}
    customer_ids = {row["customer_id"] for row in customers}
    product_ids = {row["product_id"] for row in products}

    assert len(company_ids) == len(companies)
    assert len(customer_ids) == len(customers)
    assert len(product_ids) == len(products)
    assert {row["company_id"] for row in products} <= company_ids
    assert {row["company_id"] for row in financials} <= company_ids
    assert {row["customer_id"] for row in orders} <= customer_ids
    assert {row["product_id"] for row in orders} <= product_ids
    assert {row["product_id"] for row in inventory} <= product_ids


def test_public_and_synthetic_records_are_explicitly_separated():
    metrics = read_csv("robot_market_metrics")
    public_metrics = [row for row in metrics if row["is_synthetic"] == "false"]

    assert len(public_metrics) == 4
    assert all(row["source_url"].startswith("https://") for row in public_metrics)

    synthetic_tables = [
        "robot_companies",
        "robot_customers",
        "robot_company_financials",
        "robot_products",
        "robot_sales_orders",
        "robot_inventory",
    ]
    assert all(
        row["is_synthetic"] == "true"
        for table_name in synthetic_tables
        for row in read_csv(table_name)
    )


def test_order_and_inventory_derived_values_are_consistent():
    for order in read_csv("robot_sales_orders"):
        quantity = int(order["quantity"])
        price = float(order["unit_list_price_cny"])
        discount = float(order["discount_rate"])
        cost = float(order["unit_cost_cny"])
        revenue = float(order["net_revenue_cny"])
        gross_profit = float(order["gross_profit_cny"])

        assert revenue == round(quantity * price * (1 - discount), 2)
        assert gross_profit == round(revenue - quantity * cost, 2)

    for stock in read_csv("robot_inventory"):
        on_hand = int(stock["on_hand_qty"])
        reserved = int(stock["reserved_qty"])
        assert int(stock["available_qty"]) == on_hand - reserved
        assert float(stock["inventory_value_cny"]) == on_hand * float(
            stock["unit_cost_cny"]
        )
