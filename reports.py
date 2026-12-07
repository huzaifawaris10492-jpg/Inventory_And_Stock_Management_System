from data import products, branches, batches
from validation import (
    is_int, is_amount, is_valid_history_entry, safe_text, has_valid_inventory_structure, MAX_STOCK, MAX_TEXT_LENGTH, MAX_EXPIRY_DAYS,
)

PRODUCT_FIELDS = ("price", "cost", "reorder_level")
PRODUCT_TEXT_FIELDS = ("name", "category")
BATCH_FIELDS = ("batch", "product", "branch", "quantity", "expiry_days")
VALUE_KEYS = ("cost_value", "sales_value", "profit")
SALE_SIGN = {"sale": 1, "customer_return": -1}


def usable_products():
    return {
        pid: p for pid, p in products.items()
        if isinstance(p, dict) and all(is_amount(p.get(field)) for field in PRODUCT_FIELDS)
        and all(isinstance(p.get(field), str) and bool(p[field].strip()) for field in PRODUCT_TEXT_FIELDS)
    }


def clean_inventory(branch_id, catalog):
    branch = branches.get(branch_id)
    inventory = branch.get("inventory") if isinstance(branch, dict) else None
    if not isinstance(inventory, dict):
        return {}
    return {pid: qty for pid, qty in inventory.items() if pid in catalog and is_int(qty) and 0 <= qty <= MAX_STOCK}


def corrupt_stock_products(branch_id, catalog):
    branch = branches.get(branch_id)
    inventory = branch.get("inventory") if isinstance(branch, dict) else None
    if not isinstance(inventory, dict):
        return set()
    return {
        pid for pid, qty in inventory.items()
        if pid in catalog and not (is_int(qty) and 0 <= qty <= MAX_STOCK)
    }


def check_data_integrity():
    problems = []
    catalog = usable_products()
    for pid in products:
        if pid not in catalog:
            problems.append(f"Product {safe_text(pid)}: name, category, price, cost or reorder_level missing or invalid")
    for bid, branch in branches.items():
        inventory = branch.get("inventory") if isinstance(branch, dict) else None
        if not isinstance(inventory, dict):
            problems.append(f"Branch {safe_text(bid)}: inventory is missing or corrupt (not a dictionary)")
            continue
        for pid, qty in inventory.items():
            if pid not in products:
                problems.append(f"Branch {safe_text(bid)}: stock for unknown product {safe_text(pid)}")
            elif not is_int(qty) or not 0 <= qty <= MAX_STOCK:
                problems.append(f"Branch {safe_text(bid)}: invalid stock {safe_text(qty)} for {safe_text(pid)}")
    return problems


def check_history_integrity(history):
    problems = []
    if not isinstance(history, list):
        return [f"History must be a list, got {type(history).__name__}"]
    for position, entry in enumerate(history, start=1):
        if not isinstance(entry, dict):
            problems.append(f"History entry #{position}: not a dictionary")
        elif (entry.get("status") == "SUCCESS" and isinstance(entry.get("type"), str) and entry["type"] in SALE_SIGN
              and not is_valid_history_entry(entry)):
            problems.append(
                f"History entry #{position} ({safe_text(entry.get('id'))}): invalid quantity, branch or product, ignored"
            )
    return problems


def total_units():
    catalog = usable_products()
    return sum(sum(clean_inventory(bid, catalog).values()) for bid in branches)


def classify_batch(expiry_days):
    if expiry_days <= 0:
        return "Expired"
    if expiry_days <= 7:
        return "Critical"
    if expiry_days <= 30:
        return "Expiring Soon"
    return "Safe"


def _batch_problem(batch, seen_ids):
    if not isinstance(batch, dict):
        return "record is not a dictionary"
    missing = [field for field in BATCH_FIELDS if field not in batch]
    if missing:
        return f"missing field(s): {', '.join(missing)}"
    batch_id = batch["batch"]
    if (not isinstance(batch_id, str) or not batch_id.strip()
            or len(batch_id) > MAX_TEXT_LENGTH or not batch_id.isprintable()):
        return f"invalid batch id (must be non-empty printable text, max {MAX_TEXT_LENGTH} characters)"
    if batch_id in seen_ids:
        return "duplicate batch id"
    if not isinstance(batch["product"], str) or batch["product"] not in products:
        return f"unknown product {safe_text(batch['product'])}"
    if not isinstance(batch["branch"], str) or batch["branch"] not in branches:
        return f"unknown branch {safe_text(batch['branch'])}"
    if not is_int(batch["quantity"]) or not 0 < batch["quantity"] <= MAX_STOCK:
        return f"quantity must be a whole number from 1 to {MAX_STOCK}, got {safe_text(batch['quantity'])}"
    if not is_int(batch["expiry_days"]) or abs(batch["expiry_days"]) > MAX_EXPIRY_DAYS:
        return f"expiry_days must be a whole number within +/-{MAX_EXPIRY_DAYS}, got {safe_text(batch['expiry_days'])}"
    return None


def generate_expiry_report():
    report: dict = {}
    issues: list = []
    seen_ids: set = set()
    for position, batch in enumerate(batches, start=1):
        problem = _batch_problem(batch, seen_ids)
        if problem:
            label = batch.get("batch") if isinstance(batch, dict) else None
            issues.append(f"Batch #{position} ({safe_text(label)}): {problem}")
            continue
        seen_ids.add(batch["batch"])
        report.setdefault(batch["branch"], []).append({
            "batch": batch["batch"],
            "product": batch["product"],
            "quantity": batch["quantity"],
            "expiry_days": batch["expiry_days"],
            "status": classify_batch(batch["expiry_days"]),
        })
    return report, issues


def generate_reorder_report():
    catalog = usable_products()
    report = {}
    for branch_id in branches:
        flagged = [
            {"product": pid, "current_stock": qty, "reorder_level": catalog[pid]["reorder_level"]}
            for pid, qty in clean_inventory(branch_id, catalog).items()
            if qty <= catalog[pid]["reorder_level"]
        ]
        if flagged:
            report[branch_id] = flagged
    return report


def calculate_branch_value(branch_id):
    catalog = usable_products()
    inventory = clean_inventory(branch_id, catalog)
    cost_value = sum(qty * catalog[pid]["cost"] for pid, qty in inventory.items())
    sales_value = sum(qty * catalog[pid]["price"] for pid, qty in inventory.items())
    return {"cost_value": cost_value, "sales_value": sales_value, "profit": sales_value - cost_value}


def calculate_stock_value():
    per_branch = {bid: calculate_branch_value(bid) for bid in branches}
    company = {key: sum(v[key] for v in per_branch.values()) for key in VALUE_KEYS}
    return {"branches": per_branch, "company": company}


def _top(values, pick=max):
    if not values or not any(values.values()):
        return None
    return pick(values, key=lambda key: values[key])


def generate_sales_report(history):
    catalog = usable_products()
    units = {pid: 0 for pid in catalog}
    revenue = {pid: 0 for pid in catalog}
    cost = {pid: 0 for pid in catalog}
    revenue_by_branch = {bid: 0 for bid in branches}

    for txn in history:
        if not isinstance(txn, dict) or txn.get("status") != "SUCCESS":
            continue
        txn_type = txn.get("type")
        sign = SALE_SIGN.get(txn_type) if isinstance(txn_type, str) else None
        if sign is None or not is_valid_history_entry(txn) or txn["product"] not in catalog:
            continue
        pid, bid, quantity = txn["product"], txn["branch"], txn["quantity"]
        qty = sign * quantity
        units[pid] += qty
        revenue[pid] += qty * catalog[pid]["price"]
        cost[pid] += qty * catalog[pid]["cost"]
        revenue_by_branch[bid] = revenue_by_branch.get(bid, 0) + qty * catalog[pid]["price"]

    profit = {pid: revenue[pid] - cost[pid] for pid in catalog}
    total_revenue, total_cost = sum(revenue.values()), sum(cost.values())

    return {
        "total_revenue": total_revenue,
        "total_cost": total_cost,
        "gross_profit": total_revenue - total_cost,
        "total_units_sold": sum(units.values()),
        "units_by_product": units,
        "revenue_by_product": revenue,
        "cost_by_product": cost,
        "profit_by_product": profit,
        "revenue_by_branch": revenue_by_branch,
        "best_selling_product": _top(units),
        "worst_selling_product": _top(units, min),
        "highest_revenue_product": _top(revenue),
        "highest_profit_product": _top(profit),
        "highest_revenue_branch": _top(revenue_by_branch),
    }


def reconcile_status(system_qty, physical_qty):
    if physical_qty == system_qty:
        return "MATCHED"
    return "SHORTAGE" if physical_qty < system_qty else "EXCESS"


def reconcile_inventory(physical_stock):
    report: dict = {}
    issues: list = []
    if not isinstance(physical_stock, dict):
        return report, ["Physical stock must be a dictionary of branch -> product -> count"]
    catalog = usable_products()

    for branch_id, counted in physical_stock.items():
        if not isinstance(counted, dict):
            issues.append(f"Branch {safe_text(branch_id)}: physical count is not a dictionary")
            continue
        if not has_valid_inventory_structure(branch_id):
            issues.append(f"Branch {safe_text(branch_id)}: inventory is missing or corrupt (not a dictionary), cannot reconcile")
            continue
        system = clean_inventory(branch_id, catalog)
        if branch_id not in branches:
            issues.append(f"Branch {safe_text(branch_id)} in the physical count does not exist")
            continue
        if not isinstance(counted, dict):
            issues.append(f"Branch {safe_text(branch_id)}: physical count is not a dictionary")
            continue
        system = clean_inventory(branch_id, catalog)
        corrupt = corrupt_stock_products(branch_id, catalog)
        rows = {}
        for product_id, physical_qty in counted.items():
            if product_id not in catalog:
                issues.append(f"Branch {safe_text(branch_id)}: unknown product {safe_text(product_id)} in physical count")
            elif not is_int(physical_qty) or not 0 <= physical_qty <= MAX_STOCK:
                issues.append(f"Branch {safe_text(branch_id)}: invalid count {safe_text(physical_qty)} for {safe_text(product_id)}")
            elif product_id in corrupt:
                issues.append(f"Branch {safe_text(branch_id)}: system stock for {safe_text(product_id)} is corrupt, cannot reconcile")
            else:
                system_qty = system.get(product_id, 0)
                rows[product_id] = {
                    "system": system_qty,
                    "physical": physical_qty,
                    "difference": physical_qty - system_qty,
                    "status": reconcile_status(system_qty, physical_qty),
                }
        issues.extend(
            f"Branch {safe_text(branch_id)}: product {pid} has system stock but was not counted"
            for pid in system if pid not in counted
        )
        report[branch_id] = rows
    return report, issues
