import math

from data import products, branches

VALID_TYPES = {"purchase", "sale", "customer_return", "supplier_return", "transfer"}

MAX_QUANTITY = 1_000_000      
MAX_STOCK = 10_000_000        
MAX_TEXT_LENGTH = 64         

_SIMPLE_FIELDS = ["id", "type", "branch", "product", "quantity"]
REQUIRED_FIELDS = {
    "purchase": _SIMPLE_FIELDS,
    "sale": _SIMPLE_FIELDS,
    "customer_return": _SIMPLE_FIELDS,
    "supplier_return": _SIMPLE_FIELDS,
    "transfer": ["id", "type", "from_branch", "to_branch", "product", "quantity"],
}


TEXT_FIELDS = ("id", "type", "branch", "from_branch", "to_branch", "product")



def is_int(value):
    """True for real integers only (bool is a subclass of int, so exclude it)."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_amount(value):
    return is_number(value) and math.isfinite(value) and value >= 0


def clean_text(value, limit=60):
    text = str(value)
    text = "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in text)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def safe_text(value, limit=40):
    return repr(clean_text(value, limit))


def normalize_id(value):
    return value.strip().casefold() if isinstance(value, str) else None


def get_inventory(branch_id):
    branch = branches[branch_id]
    if not isinstance(branch.get("inventory"), dict):
        branch["inventory"] = {}
    return branch["inventory"]


def total_quantity(history, **filters):
    return sum(
        t["quantity"]
        for t in history
        if isinstance(t, dict) and t.get("status") == "SUCCESS" and is_int(t.get("quantity"))
        and all(t.get(key) == value for key, value in filters.items())
    )


def run_checks(txn, history, *checks):
    for check in checks:
        ok, reason = check(txn, history)
        if not ok:
            return False, reason
    return True, ""


def validate_transaction(txn, history):
    if not isinstance(txn, dict):
        return False, f"Transaction must be a dictionary, got {type(txn).__name__}"
    if not isinstance(history, list):
        return False, f"History must be a list, got {type(history).__name__}"

    ok, reason = run_checks(
        txn, history,
        check_required_fields,
        check_field_types,
        check_duplicate_id,
        check_valid_type,
        check_valid_quantity,
        check_valid_branches,
        check_valid_product,
    )
    if not ok:
        return False, reason
    return TYPE_CHECKS[txn["type"]](txn, history)



def check_required_fields(txn, history):
    txn_type = txn.get("type")
    required = REQUIRED_FIELDS.get(txn_type, ["id", "type"]) if isinstance(txn_type, str) else ["id", "type"]
    missing = [field for field in required if field not in txn]
    if missing:
        return False, f"Missing required field(s): {', '.join(missing)}"
    return True, ""


def check_field_types(txn, history):
    def clean(value):
        return (isinstance(value, str) and bool(value.strip())
                and len(value) <= MAX_TEXT_LENGTH and value.isprintable())

    bad = [f"{f}={safe_text(txn[f])}" for f in TEXT_FIELDS if f in txn and not clean(txn[f])]
    if bad:
        return False, (f"Invalid value (must be non-empty printable text, "
                       f"max {MAX_TEXT_LENGTH} characters): {', '.join(bad)}")
    return True, ""


def check_duplicate_id(txn, history):
    key = normalize_id(txn["id"])
    existing_ids = {normalize_id(t.get("id")) for t in history if isinstance(t, dict)}
    if key in existing_ids:
        return False, f"Duplicate transaction ID: {safe_text(txn['id'])}"
    return True, ""


def check_valid_type(txn, history):
    if txn["type"] not in VALID_TYPES:
        return False, f"Invalid transaction type: {safe_text(txn['type'])}"
    return True, ""


def check_valid_quantity(txn, history):
    quantity = txn["quantity"]
    if not is_int(quantity):
        return False, f"Invalid quantity (must be a whole number): {safe_text(quantity)}"
    if quantity == 0:
        return False, "Quantity cannot be zero"
    if quantity < 0:
        return False, f"Quantity cannot be negative: {quantity}"
    if quantity > MAX_QUANTITY:
        return False, f"Quantity too large: requested {quantity}, maximum per transaction is {MAX_QUANTITY}"
    return True, ""


def check_valid_branches(txn, history):
    keys = ("from_branch", "to_branch") if txn["type"] == "transfer" else ("branch",)
    for key in keys:
        if txn[key] not in branches:
            return False, f"Invalid branch: {safe_text(txn[key])}"
        if not isinstance(branches[txn[key]], dict):
            return False, f"Branch record is corrupt: {safe_text(txn[key])}"
    return True, ""


def check_valid_product(txn, history):
    if txn["product"] not in products:
        return False, f"Invalid product: {safe_text(txn['product'])}"
    if not isinstance(products[txn["product"]], dict):
        return False, f"Product record is corrupt: {safe_text(txn['product'])}"
    return True, ""



def _current_stock(inventory, product_id):
    current = inventory.get(product_id, 0)
    return current if is_int(current) and current >= 0 else None


def check_sufficient_stock(txn, inventory):
    requested = txn["quantity"]
    available = _current_stock(inventory, txn["product"])
    if available is None:
        return False, f"Stock record for {txn['product']} is corrupt, transaction refused"
    if requested > available:
        return False, (
            f"Insufficient stock for {txn['product']}: available {available}, requested {requested}"
        )
    return True, ""


def check_room_for_stock(txn, inventory):
    current = _current_stock(inventory, txn["product"])
    if current is None:
        return False, f"Stock record for {txn['product']} is corrupt, transaction refused"
    if current + txn["quantity"] > MAX_STOCK:
        return False, (
            f"Stock limit exceeded for {txn['product']}: current {current}, "
            f"adding {txn['quantity']}, maximum {MAX_STOCK}"
        )
    return True, ""


def check_transfer_branches_differ(txn):
    if txn["from_branch"] == txn["to_branch"]:
        return False, "Transfer source and destination branches must differ"
    return True, ""


def check_return_within_limit(txn, history):
    where = {"branch": txn["branch"], "product": txn["product"]}
    total_sold = total_quantity(history, type="sale", **where)
    total_returned = total_quantity(history, type="customer_return", **where)
    remaining_returnable = total_sold - total_returned
    requested = txn["quantity"]

    if requested > remaining_returnable:
        return False, (
            f"Customer return exceeds remaining returnable quantity: "
            f"sold {total_sold}, already returned {total_returned}, "
            f"remaining {remaining_returnable}, requested {requested}"
        )
    return True, ""


def _check_purchase(txn, history):
    return check_room_for_stock(txn, get_inventory(txn["branch"]))


def _check_customer_return(txn, history):
    ok, reason = check_return_within_limit(txn, history)
    if not ok:
        return False, reason
    return check_room_for_stock(txn, get_inventory(txn["branch"]))


def _check_stock_in_branch(txn, history):
    return check_sufficient_stock(txn, get_inventory(txn["branch"]))


def _check_transfer(txn, history):
    ok, reason = check_transfer_branches_differ(txn)
    if not ok:
        return False, reason
    ok, reason = check_sufficient_stock(txn, get_inventory(txn["from_branch"]))
    if not ok:
        return False, reason
    return check_room_for_stock(txn, get_inventory(txn["to_branch"]))


TYPE_CHECKS = {
    "purchase": _check_purchase,
    "sale": _check_stock_in_branch,
    "supplier_return": _check_stock_in_branch,
    "customer_return": _check_customer_return,
    "transfer": _check_transfer,
}
