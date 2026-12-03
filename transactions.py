from typing import Any

from validation import validate_transaction, get_inventory, is_int, MAX_STOCK


def build_result(txn: Any, status: str, reason: str, **extra: Any) -> dict[str, Any]:
    base = dict(txn) if isinstance(txn, dict) else {"raw": repr(txn)[:200]}
    return {**base, **extra, "status": status, "reason": reason}


def process_transaction(txn: Any, history: Any) -> dict[str, Any]:
    try:
        is_valid, reason = validate_transaction(txn, history)
    except Exception as error:
        return build_result(txn, "REJECTED", f"Validation error: {error}")

    if not is_valid:
        return build_result(txn, "REJECTED", reason)

    touched = _affected_branches(txn)
    snapshot = {branch_id: dict(get_inventory(branch_id)) for branch_id in touched}
    try:
        _HANDLERS[txn["type"]](txn)
    except Exception as error:
        for branch_id, saved in snapshot.items():
            inventory = get_inventory(branch_id)
            inventory.clear()
            inventory.update(saved)
        return build_result(txn, "REJECTED", f"Rolled back, stock unchanged: {error}")

    return build_result(txn, "SUCCESS", "OK")


def process_all(txn_list: Any, history: Any = None) -> list[dict[str, Any]]:
    if not isinstance(txn_list, (list, tuple)):
        return [] if history is None or not isinstance(history, list) else history
    if history is None:
        history = []
    if not isinstance(history, list):
        reason = f"History must be a list, got {type(history).__name__}"
        return [build_result(txn, "REJECTED", reason) for txn in txn_list]
    for txn in txn_list:
        history.append(process_transaction(txn, history))
    return history


def process_purchase(txn):
    _adjust_stock(txn["branch"], txn["product"], +txn["quantity"])


def process_sale(txn):
    _adjust_stock(txn["branch"], txn["product"], -txn["quantity"])


def process_customer_return(txn):
    _adjust_stock(txn["branch"], txn["product"], +txn["quantity"])


def process_supplier_return(txn):
    _adjust_stock(txn["branch"], txn["product"], -txn["quantity"])


def transfer_stock(txn):
    _adjust_stock(txn["from_branch"], txn["product"], -txn["quantity"])
    _adjust_stock(txn["to_branch"], txn["product"], +txn["quantity"])


_HANDLERS = {
    "purchase": process_purchase,
    "sale": process_sale,
    "customer_return": process_customer_return,
    "supplier_return": process_supplier_return,
    "transfer": transfer_stock,
}


def _affected_branches(txn):
    if txn["type"] == "transfer":
        return [txn["from_branch"], txn["to_branch"]]
    return [txn["branch"]]


def _adjust_stock(branch_id, product_id, delta):
    inventory = get_inventory(branch_id)
    current = inventory.get(product_id, 0)
    if not is_int(current) or current < 0:
        raise ValueError(f"stock of {product_id} in {branch_id} is corrupt: {current!r}")
    new_quantity = current + delta
    if new_quantity < 0:
        raise ValueError(f"stock of {product_id} in {branch_id} would become {new_quantity}")
    if new_quantity > MAX_STOCK:
        raise ValueError(f"stock of {product_id} in {branch_id} would exceed {MAX_STOCK}")
    inventory[product_id] = new_quantity
