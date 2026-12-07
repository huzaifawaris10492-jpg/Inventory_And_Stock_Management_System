import math

from data import products, branches
from validation import clean_text, MAX_TEXT_LENGTH
from reports import (
    generate_expiry_report, generate_reorder_report, calculate_stock_value, generate_sales_report,
    reconcile_inventory, check_data_integrity, check_history_integrity, total_units,
)

WIDTH = 48


def make_money_formatter(symbol="$"):
    def money(amount):
        if not isinstance(amount, (int, float)) or isinstance(amount, bool) or not math.isfinite(amount):
            return "N/A"
        sign = "-" if round(amount, 2) < 0 else ""
        return f"{sign}{symbol}{abs(amount):,.2f}"
    return money


def print_section(title, *lines):
    print()
    print(title)
    print("-" * 25)
    for line in lines:
        print(line)


def _name(table, key):
    if not key:
        return "N/A"
    record = table.get(key)
    return clean_text(record.get("name", key) if isinstance(record, dict) else key)


def print_reports(history, physical_stock):
    money = make_money_formatter()
    reconciliation, recon_issues = reconcile_inventory(physical_stock)
    expiry, expiry_issues = generate_expiry_report()
    valuation = calculate_stock_value()
    sales = generate_sales_report(history)

    print("=" * WIDTH)
    print("DETAILED REPORTS")
    print("=" * WIDTH)

    print_section("Transaction Log", *[
        f"{clean_text(t.get('id'), 20):<5} {clean_text(t.get('status'), 9):<9} "
        f"{clean_text(t.get('type'), 16):<16} {clean_text(t.get('reason'), 200)}"
        for t in history if isinstance(t, dict)
    ] or ["(no transactions)"])

    print_section("Expiry Report (per branch)", *[
        f"{bid} {_name(branches, bid)}: {clean_text(b['batch'], MAX_TEXT_LENGTH)} {b['product']} qty {b['quantity']}, "
        f"{b['expiry_days']} days -> {b['status']}"
        for bid, rows in expiry.items() for b in rows
    ] or ["(no valid batches)"], *[f"Skipped: {issue}" for issue in expiry_issues])

    print_section("Reorder Report", *[
        f"{bid} {_name(branches, bid)}: {r['product']} stock {r['current_stock']} <= level {r['reorder_level']}"
        for bid, rows in generate_reorder_report().items() for r in rows
    ] or ["(nothing to reorder)"])

    print_section("Stock Valuation", *[
        f"{bid} {_name(branches, bid)}: cost {money(v['cost_value'])}, "
        f"sales {money(v['sales_value'])}, profit {money(v['profit'])}"
        for bid, v in valuation["branches"].items()
    ], "Company: cost {cost_value}, sales {sales_value}, profit {profit}".format(
        **{k: money(v) for k, v in valuation["company"].items()}))

    print_section(
        "Sales Analytics (net of customer returns)",
        f"Units sold: {sales['total_units_sold']}",
        f"Best-selling: {_name(products, sales['best_selling_product'])}",
        f"Worst-selling: {_name(products, sales['worst_selling_product'])}",
        f"Highest revenue product: {_name(products, sales['highest_revenue_product'])}",
        f"Highest profit product: {_name(products, sales['highest_profit_product'])}",
        f"Highest revenue branch: {_name(branches, sales['highest_revenue_branch'])}",
    )

    print_section("Reconciliation", *[
        f"{bid} {pid}: system {r['system']}, physical {r['physical']}, "
        f"difference {r['difference']:+d} -> {r['status']}"
        for bid, rows in reconciliation.items() for pid, r in rows.items()
    ] or ["(nothing counted)"], *[f"Issue: {issue}" for issue in recon_issues])

    problems = check_data_integrity() + check_history_integrity(history)
    if problems:
        print_section("Data Warnings", *problems)
    print()


def generate_inventory_dashboard(history, physical_stock):
    money = make_money_formatter()
    valuation = calculate_stock_value()["company"]
    sales = generate_sales_report(history)
    expiry, _ = generate_expiry_report()
    reconciliation, recon_issues = reconcile_inventory(physical_stock)

    statuses = [t.get("status") for t in history if isinstance(t, dict)]
    low_stock_products = {r["product"] for rows in generate_reorder_report().values() for r in rows}
    expiry_counts = [b["status"] for rows in expiry.values() for b in rows]
    recon_counts = [r["status"] for rows in reconciliation.values() for r in rows.values()]

    print("=" * WIDTH)
    print("INVENTORY MANAGEMENT DASHBOARD".center(WIDTH).rstrip())
    print("=" * WIDTH)
    print(f"Branches: {len(branches)}")
    print(f"Products: {len(products)}")
    print_section("Transactions",
                  f"Processed: {len(history)}",
                  f"Successful: {statuses.count('SUCCESS')}",
                  f"Rejected: {statuses.count('REJECTED')}")
    print_section("Inventory",
                  f"Total Units: {total_units()}",
                  f"Inventory Cost Value: {money(valuation['cost_value'])}",
                  f"Potential Sales Value: {money(valuation['sales_value'])}",
                  f"Potential Profit: {money(valuation['profit'])}")
    print_section("Sales",
                  f"Revenue: {money(sales['total_revenue'])}",
                  f"Cost: {money(sales['total_cost'])}",
                  f"Gross Profit: {money(sales['gross_profit'])}",
                  f"Top Product: {_name(products, sales['highest_revenue_product'])}",
                  f"Top Branch: {_name(branches, sales['highest_revenue_branch'])}")
    print_section("Stock Alerts",
                  f"Low Stock Products: {len(low_stock_products)}",
                  f"Critical Expiry Batches: {expiry_counts.count('Critical')}",
                  f"Expired Batches: {expiry_counts.count('Expired')}")
    print_section("Reconciliation",
                  f"Matched: {recon_counts.count('MATCHED')}",
                  f"Shortages: {recon_counts.count('SHORTAGE')}",
                  f"Excess: {recon_counts.count('EXCESS')}",
                  f"Unable to Reconcile: {len(recon_issues)}" +
                  (" — see Detailed Reports" if recon_issues else ""))
    print()
    print("=" * WIDTH)
