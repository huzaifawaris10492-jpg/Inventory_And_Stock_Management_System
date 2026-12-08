import contextlib
import copy
import inspect
import io
import math
import os
import random
import subprocess
import sys
import time

import dashboard
import data
import main as main_module
import reports
import transactions as txmod
import validation
from transactions import process_all, process_transaction 
from validation import total_quantity, validate_transaction

ORIGINAL = {name: copy.deepcopy(getattr(data, name)) for name in ("products", "branches", "batches")}


def reset_data():
    for name in ("products", "branches"):
        live = getattr(data, name)
        live.clear()
        live.update(copy.deepcopy(ORIGINAL[name]))
    data.batches[:] = copy.deepcopy(ORIGINAL["batches"])


def setup_function(_function=None):
    reset_data()


def stock(branch, product):
    return data.branches[branch]["inventory"].get(product, 0)


def all_stock():
    return copy.deepcopy({b: v["inventory"] for b, v in data.branches.items()})


def sale(**overrides):
    return {"id": "X1", "type": "sale", "branch": "B001", "product": "P001", "quantity": 1, **overrides}


def transfer(**overrides):
    return {"id": "X1", "type": "transfer", "from_branch": "B001", "to_branch": "B002",
            "product": "P001", "quantity": 1, **overrides}


def without(txn, key):
    return {k: v for k, v in txn.items() if k != key}


def run(txn, history=None):
    return process_transaction(txn, [] if history is None else history)


def assert_rejected(result, *words):
    assert result["status"] == "REJECTED", result
    for word in words:
        assert word in result["reason"], result["reason"]


def history_with(*txns):
    return process_all(list(txns))


def test_sale_reduces_stock():
    assert run(sale(quantity=5))["status"] == "SUCCESS"
    assert stock("B001", "P001") == 45


def test_purchase_increases_stock():
    assert run(sale(type="purchase", quantity=20))["status"] == "SUCCESS"
    assert stock("B001", "P001") == 70


def test_supplier_return_reduces_stock():
    assert run(sale(type="supplier_return", quantity=10))["status"] == "SUCCESS"
    assert stock("B001", "P001") == 40


def test_customer_return_after_sale_increases_stock():
    history = history_with(sale(id="S1", quantity=5))
    result = process_transaction(sale(id="R1", type="customer_return", quantity=2), history)
    assert result["status"] == "SUCCESS" and stock("B001", "P001") == 47


def test_transfer_moves_stock():
    assert run(transfer(quantity=10))["status"] == "SUCCESS"
    assert stock("B001", "P001") == 40 and stock("B002", "P001") == 40


def test_every_result_has_status_and_reason():
    for result in process_all(data.transactions + data.demo_transactions):
        assert result["status"] in ("SUCCESS", "REJECTED") and result["reason"]


def test_sale_more_than_stock_rejected_with_quantities():
    assert_rejected(run(sale(quantity=51)), "available 50", "requested 51")
    assert stock("B001", "P001") == 50


def test_supplier_return_more_than_stock_rejected():
    assert_rejected(run(sale(type="supplier_return", quantity=51)), "available 50", "requested 51")


def test_transfer_more_than_source_stock_rejected_and_nothing_moves():
    before = all_stock()
    assert_rejected(run(transfer(quantity=51)), "available 50", "requested 51")
    assert all_stock() == before


def test_selling_exact_stock_allowed_then_next_sale_rejected():
    history = history_with(sale(id="A", quantity=50))
    assert stock("B001", "P001") == 0
    assert_rejected(process_transaction(sale(id="B"), history), "available 0")


def test_rejected_transactions_leave_all_stock_unchanged():
    before = all_stock()
    bad = [sale(quantity=0), sale(quantity=-1), sale(product="NOPE"), sale(branch="NOPE"),
           sale(type="refund"), transfer(to_branch="B001"), sale(quantity=999)]
    for number, txn in enumerate(bad):
        assert run({**txn, "id": f"Z{number}"})["status"] == "REJECTED"
    assert all_stock() == before


def test_return_spec_example_sold_5_returned_2_attempt_4_rejected():
    history = history_with(sale(id="S1", quantity=5), sale(id="R1", type="customer_return", quantity=2))
    result = process_transaction(sale(id="R2", type="customer_return", quantity=4), history)
    assert_rejected(result, "sold 5", "already returned 2", "remaining 3", "requested 4")


def test_return_of_exact_remaining_quantity_allowed():
    history = history_with(sale(id="S1", quantity=5), sale(id="R1", type="customer_return", quantity=2))
    assert process_transaction(sale(id="R2", type="customer_return", quantity=3), history)["status"] == "SUCCESS"


def test_return_without_any_sale_rejected():
    assert_rejected(run(sale(type="customer_return")), "sold 0")


def test_return_checks_same_branch_and_product_only():
    history = history_with(sale(id="S1", quantity=5))
    assert_rejected(process_transaction(sale(id="R1", type="customer_return", branch="B002"), history))
    assert_rejected(process_transaction(sale(id="R2", type="customer_return", product="P002"), history))


def test_rejected_sale_does_not_count_as_sold():
    history = history_with(sale(id="S1", quantity=999))
    assert total_quantity(history, type="sale") == 0
    assert_rejected(process_transaction(sale(id="R1", type="customer_return"), history))


def test_invalid_product_branch_and_type():
    assert_rejected(run(sale(product="P999")), "Invalid product")
    assert_rejected(run(sale(branch="B999")), "Invalid branch")
    assert_rejected(run(sale(type="gift")), "Invalid transaction type")


def test_invalid_transfer_branches_and_same_branch():
    assert_rejected(run(transfer(from_branch="B999")), "Invalid branch")
    assert_rejected(run(transfer(to_branch="B999")), "Invalid branch")
    assert_rejected(run(transfer(to_branch="B001")), "must differ")
    assert_rejected(run(transfer(product="P999")), "Invalid product")


def test_duplicate_transaction_id_even_if_first_was_rejected():
    history = history_with(sale(id="D1", quantity=0))
    assert_rejected(process_transaction(sale(id="D1"), history), "Duplicate")


def test_bad_quantities():
    assert_rejected(run(sale(quantity=0)), "zero")
    assert_rejected(run(sale(quantity=-3)), "negative")
    assert_rejected(run(sale(quantity="3")), "Invalid quantity")
    assert_rejected(run(sale(quantity=1.5)), "Invalid quantity")
    assert_rejected(run(sale(quantity=True)), "Invalid quantity")
    assert_rejected(run(sale(quantity=None)), "Invalid quantity")


def test_missing_fields():
    for field in ("id", "type", "branch", "product", "quantity"):
        assert_rejected(run(without(sale(), field)), "Missing", field)
    assert_rejected(run(without(transfer(), "to_branch")), "to_branch")
    assert_rejected(run({}), "Missing")


def test_malformed_transactions_are_rejected_not_crashing():
    bad = ["sale", None, 42, [], {}, sale(id=["x"]), sale(id=""), sale(id=7), sale(product=["P001"]),
           sale(type=["sale"]), sale(branch={"a": 1}), transfer(from_branch=["B001"]), sale(product=None)]
    for txn in bad:
        assert run(txn)["status"] == "REJECTED", txn


def test_malformed_ids_in_history_do_not_break_duplicate_check():
    history = process_all([sale(id=["x"]), sale(id=None), "junk"])
    assert process_transaction(sale(id="OK1"), history)["status"] == "SUCCESS"


def test_empty_inventory_branch_handles_every_type():
    data.branches["B009"] = {"name": "Empty", "inventory": {}}
    assert_rejected(run(sale(branch="B009")), "available 0")
    assert_rejected(run(sale(branch="B009", type="supplier_return")), "available 0")
    assert run(sale(branch="B009", type="purchase", quantity=5))["status"] == "SUCCESS"
    assert stock("B009", "P001") == 5


def test_transfer_into_branch_without_that_product_works():
    data.branches["B009"] = {"name": "Empty", "inventory": {}}
    assert run(transfer(to_branch="B009", quantity=5))["status"] == "SUCCESS"
    assert stock("B001", "P001") == 45 and stock("B009", "P001") == 5


def test_branch_with_no_inventory_key_or_none_inventory():
    data.branches["B008"] = {"name": "No inventory key"}
    data.branches["B007"] = {"name": "None inventory", "inventory": None}
    assert_rejected(run(sale(branch="B008")), "available 0")
    assert run(sale(id="P8", branch="B008", type="purchase"))["status"] == "SUCCESS"
    assert data.branches["B008"]["inventory"] == {"P001": 1}
    assert_rejected(run(sale(id="P7", branch="B007", type="purchase")), "corrupt")
    assert data.branches["B007"]["inventory"] is None


def test_failure_during_processing_rolls_back_source_stock():
    data.branches["B002"]["inventory"]["P001"] = "corrupt"
    before = stock("B001", "P001")
    result = run(transfer(quantity=5))
    assert result["status"] == "REJECTED"
    assert stock("B001", "P001") == before


def test_process_all_empty_none_and_tuple_inputs():
    assert process_all([]) == [] and process_all(None) == []
    assert len(process_all((sale(id="A"), sale(id="B")))) == 2


def test_process_all_detects_duplicates_within_one_run():
    history = process_all([sale(id="A"), sale(id="A")])
    assert [t["status"] for t in history] == ["SUCCESS", "REJECTED"]


def test_validate_transaction_does_not_change_stock():
    before = all_stock()
    validate_transaction(sale(quantity=5), [])
    assert all_stock() == before


def test_classify_batch_thresholds():
    expected = {-5: "Expired", 0: "Expired", 1: "Critical", 7: "Critical",
                8: "Expiring Soon", 30: "Expiring Soon", 31: "Safe"}
    for days, status in expected.items():
        assert reports.classify_batch(days) == status, days


def test_expiry_report_per_branch_starter_data():
    report, issues = reports.generate_expiry_report()
    assert issues == []
    assert [b["status"] for b in report["B001"]] == ["Expiring Soon", "Safe"]
    assert report["B002"][0]["status"] == "Critical"


def batch(**overrides):
    return {"batch": "BX", "product": "P001", "branch": "B001", "quantity": 5, "expiry_days": 10, **overrides}


def test_expiry_negative_days_is_expired():
    data.batches[:] = [batch(expiry_days=-4)]
    report = reports.generate_expiry_report()[0]
    assert report["B001"][0]["status"] == "Expired"


def test_expiry_bad_batches_are_reported_not_crashing():
    data.batches[:] = [
        batch(batch="OK"), batch(batch="OK"), batch(batch="U1", product="P999"), batch(batch="U2", branch="B999"),
        without(batch(batch="M1"), "expiry_days"), batch(batch="S1", expiry_days="5"),
        batch(batch="N1", quantity=-2), batch(batch="Z1", quantity=0), batch(batch="T1", expiry_days=True),
        batch(batch=["x"]), batch(batch=None), batch(batch="L1", product=["P001"]), "junk", None,
    ]
    report, issues = reports.generate_expiry_report()
    assert [b["batch"] for b in report["B001"]] == ["OK"]
    assert len(issues) == 13
    assert any("duplicate batch id" in i for i in issues)
    assert any("unknown product" in i for i in issues)
    assert any("unknown branch" in i for i in issues)
    assert any("missing field" in i for i in issues)


def test_expiry_empty_batches():
    data.batches[:] = []
    assert reports.generate_expiry_report() == ({}, [])


def test_reorder_includes_stock_at_or_below_level():
    data.branches["B001"]["inventory"]["P001"] = 10
    data.branches["B001"]["inventory"]["P002"] = 6
    data.branches["B002"]["inventory"]["P004"] = 3
    report = reports.generate_reorder_report()
    assert [r["product"] for r in report["B001"]] == ["P001"]
    assert report["B002"][0]["current_stock"] == 3


def test_reorder_ignores_unknown_product_and_bad_quantity():
    data.branches["B001"]["inventory"].update({"P999": 1, "P002": "x", "P003": -4})
    assert "B001" not in reports.generate_reorder_report()


def test_valuation_starter_data():
    result = reports.calculate_stock_value()
    assert result["branches"]["B001"] == {"cost_value": 12600, "sales_value": 19500, "profit": 6900}
    assert result["company"]["cost_value"] == 41050
    assert result["company"]["profit"] == result["company"]["sales_value"] - result["company"]["cost_value"]


def test_valuation_empty_inventory_and_no_branches():
    data.branches["B001"]["inventory"] = {}
    assert reports.calculate_branch_value("B001") == {"cost_value": 0, "sales_value": 0, "profit": 0}
    data.branches.clear()
    assert reports.calculate_stock_value()["company"] == {"cost_value": 0, "sales_value": 0, "profit": 0}


def test_branch_named_company_does_not_clash():
    data.branches["company"] = copy.deepcopy(data.branches["B001"])
    result = reports.calculate_stock_value()
    assert "company" in result["branches"] and result["company"]["cost_value"] == 41050 + 12600


def test_sales_analytics_basic_figures():
    history = process_all(data.transactions)
    result = reports.generate_sales_report(history)
    assert result["total_revenue"] == 1750 and result["total_cost"] == 975
    assert result["gross_profit"] == 775 and result["total_units_sold"] == 30
    assert result["best_selling_product"] == "P004" and result["highest_revenue_product"] == "P004"
    assert result["highest_profit_product"] == "P004" and result["highest_revenue_branch"] == "B003"


def test_sales_net_of_customer_returns():
    history = process_all([sale(id="S", quantity=5), sale(id="R", type="customer_return", quantity=2)])
    result = reports.generate_sales_report(history)
    assert result["total_units_sold"] == 3 and result["total_revenue"] == 300 and result["total_cost"] == 210


def test_worst_selling_includes_products_with_zero_sales():
    history = process_all([sale(id="A", quantity=5), sale(id="B", product="P002", quantity=2)])
    assert reports.generate_sales_report(history)["worst_selling_product"] == "P003"


def test_sales_ignore_rejected_purchases_and_transfers():
    history = process_all([sale(id="A", quantity=999), sale(id="B", type="purchase"), transfer(id="C")])
    result = reports.generate_sales_report(history)
    assert result["total_revenue"] == 0 and result["best_selling_product"] is None
    assert result["worst_selling_product"] is None and result["highest_revenue_branch"] is None


def test_sales_analytics_empty_and_junk_history():
    assert reports.generate_sales_report([])["total_units_sold"] == 0
    assert reports.generate_sales_report(["junk", None, {}, {"status": "SUCCESS"}])["total_revenue"] == 0


PHYSICAL = {"B001": {"P001": 43, "P002": 20, "P003": 14, "P004": 100}}


def test_reconciliation_statuses_and_difference():
    data.branches["B001"]["inventory"]["P001"] = 45
    report, issues = reports.reconcile_inventory(PHYSICAL)
    rows = report["B001"]
    assert rows["P001"] == {"system": 45, "physical": 43, "difference": -2, "status": "SHORTAGE"}
    assert rows["P002"]["status"] == "MATCHED" and rows["P002"]["difference"] == 0
    assert rows["P003"]["status"] == "SHORTAGE"
    data.branches["B001"]["inventory"]["P004"] = 90
    assert reports.reconcile_inventory(PHYSICAL)[0]["B001"]["P004"]["status"] == "EXCESS"
    assert issues == []

def test_has_valid_inventory_structure_rejects_non_dict_inventory():
    data.branches["B001"]["inventory"] = {"P001": 1}
    assert reports.has_valid_inventory_structure("B001") is True
    data.branches["B001"]["inventory"] = None
    assert reports.has_valid_inventory_structure("B001") is False


def test_reconcile_rejects_none_inventory_instead_of_matching():
    data.branches["B001"]["inventory"] = None
    report, issues = reports.reconcile_inventory({"B001": {"P001": 0}})
    assert "P001" not in report.get("B001", {})
    assert any("B001" in i for i in issues)


def test_reconcile_rejects_string_inventory_instead_of_matching():
    data.branches["B001"]["inventory"] = "corrupted"
    report, issues = reports.reconcile_inventory({"B001": {"P001": 0}})
    assert "P001" not in report.get("B001", {})
    assert any("B001" in i for i in issues)


def test_reconcile_rejects_list_inventory_instead_of_matching():
    data.branches["B001"]["inventory"] = [1, 2, 3]
    report, issues = reports.reconcile_inventory({"B001": {"P001": 0}})
    assert "P001" not in report.get("B001", {})
    assert any("B001" in i for i in issues)


def test_reconcile_still_reports_genuinely_empty_inventory():
    data.branches["B001"]["inventory"] = {}
    report, issues = reports.reconcile_inventory({"B001": {"P001": 5}})
    assert report["B001"]["P001"]["status"] == "EXCESS"
    assert report["B001"]["P001"]["system"] == 0
    

def test_reconciliation_invalid_input_is_reported_not_crashing():
    bad = {"B999": {"P001": 1}, "B001": {"P001": "x", "P002": -1, "P999": 5, "P003": 15}, "B002": "oops"}
    report, issues = reports.reconcile_inventory(bad)
    assert list(report["B001"]) == ["P003"]
    assert len(issues) >= 6
    assert reports.reconcile_inventory(None)[0] == {} and reports.reconcile_inventory({})[0] == {}


def test_reconciliation_flags_uncounted_products():
    issues = reports.reconcile_inventory({"B001": {"P001": 50}})[1]
    assert sum("not counted" in i for i in issues) == 3


def test_reconcile_flags_zero_stock_product_omitted_from_count_as_not_counted():
    data.branches["B001"]["inventory"]["P002"] = 0
    report, issues = reports.reconcile_inventory({"B001": {"P001": 50, "P003": 15, "P004": 100}})
    assert "P002" not in report["B001"]
    assert any("P002" in i and "was not counted" in i for i in issues)
    assert len(issues) == 1


def test_integrity_check_finds_bad_data_and_reports_skip_it():
    data.products["P005"] = {"name": "Broken", "price": "free"}
    data.branches["B001"]["inventory"].update({"P999": 3, "P002": -1})
    problems = reports.check_data_integrity()
    assert len(problems) == 3
    assert reports.calculate_stock_value()["branches"]["B001"]["cost_value"] == 12600 - 20 * 180


def test_clean_data_has_no_integrity_problems():
    assert reports.check_data_integrity() == []


def capture(function, *args):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        function(*args)
    return buffer.getvalue()


def test_dashboard_matches_starter_run():
    history = process_all(data.transactions)
    text = capture(dashboard.generate_inventory_dashboard, history, data.physical_stock)
    for line in ("Processed: 3", "Successful: 3", "Rejected: 0", "Total Units: 570", "Revenue: $1,750",
                 "Gross Profit: $775", "Top Product: Face Mask", "Top Branch: Karachi Branch",
                 "Critical Expiry Batches: 1", "Matched: 2", "Shortages: 2", "Excess: 0"):
        assert line in text, line


def test_full_demo_run_counts():
    history = process_all(data.transactions + data.demo_transactions)
    text = capture(dashboard.generate_inventory_dashboard, history, data.physical_stock)
    for line in ("Processed: 14", "Successful: 6", "Rejected: 8", "Total Units: 567", "Excess: 1", "Shortages: 1"):
        assert line in text, line


def test_dashboard_and_reports_survive_empty_everything():
    data.branches.clear()
    data.batches[:] = []
    capture(dashboard.print_reports, [], {})
    text = capture(dashboard.generate_inventory_dashboard, [], {})
    assert "Branches: 0" in text and "Top Product: N/A" in text and "Processed: 0" in text


def test_low_stock_products_counts_distinct_products():
    data.branches["B001"]["inventory"]["P004"] = 1
    data.branches["B002"]["inventory"]["P004"] = 1
    text = capture(dashboard.generate_inventory_dashboard, [], {})
    assert "Low Stock Products: 1" in text


def test_money_formatter_closure():
    assert dashboard.make_money_formatter()(43675) == "$43,675.00"
    assert dashboard.make_money_formatter("Rs ")(1500.456) == "Rs 1,500.46"


MAX_Q = validation.MAX_QUANTITY
MAX_S = validation.MAX_STOCK


def test_is_int():
    assert validation.is_int(0) and validation.is_int(-3) and validation.is_int(10 ** 20)
    for bad in (True, False, 1.0, "1", None, [1], float("nan")):
        assert not validation.is_int(bad), bad


def test_is_number():
    assert validation.is_number(1) and validation.is_number(2.5) and validation.is_number(-1)
    bad_values: list = [True, "1", None, [], {}]
    for bad in bad_values:
        assert not validation.is_number(bad), bad


def test_is_amount_rejects_negative_nan_inf_and_non_numbers():
    assert validation.is_amount(0) and validation.is_amount(99.5)
    for bad in (-1, -0.01, math.nan, math.inf, -math.inf, True, "5", None):
        assert not validation.is_amount(bad), bad


def test_is_amount_never_crashes_on_overflow_and_enforces_max():
    assert validation.is_amount(validation.MAX_AMOUNT)
    for bad in (10 ** 400, -10 ** 400, 1e308, validation.MAX_AMOUNT + 1):
        assert not validation.is_amount(bad), bad


def test_clean_text_escapes_control_characters_and_truncates():
    assert validation.clean_text("ok") == "ok"
    assert "\n" not in validation.clean_text("a\nb") and "\\n" in validation.clean_text("a\nb")
    assert "\x1b" not in validation.clean_text("\x1b[31mred")
    assert validation.clean_text("x" * 500, limit=10) == "x" * 7 + "..."
    assert validation.clean_text(None) == "None"


def test_safe_text_is_quoted_and_single_line():
    assert validation.safe_text("B001") == "'B001'"
    assert "\n" not in validation.safe_text("a\nb")
    assert len(validation.safe_text("y" * 500)) <= 45


def test_normalize_id():
    assert validation.normalize_id("  T001 ") == "t001"
    assert validation.normalize_id("T001") == validation.normalize_id("t001")
    assert validation.normalize_id(5) is None and validation.normalize_id(None) is None


def test_get_inventory_returns_live_dict_creates_missing_and_refuses_corrupt():
    live = validation.get_inventory("B001")
    live["P001"] = 7
    assert data.branches["B001"]["inventory"]["P001"] == 7
    del data.branches["B003"]["inventory"]
    assert validation.get_inventory("B003") == {} and data.branches["B003"]["inventory"] == {}
    data.branches["B002"]["inventory"] = None
    try:
        validation.get_inventory("B002")
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
    assert data.branches["B002"]["inventory"] is None


def test_get_inventory_unknown_branch_raises_keyerror():
    try:
        validation.get_inventory("NOPE")
        raise AssertionError("expected KeyError")
    except KeyError:
        pass


def test_peek_inventory_is_read_only_and_repairs_nothing():
    before = copy.deepcopy(data.branches)
    assert validation.peek_inventory("B001") == {"P001": 50, "P002": 20, "P003": 15, "P004": 100}
    data.branches["B002"]["inventory"] = None
    assert validation.peek_inventory("B002") == {} and data.branches["B002"]["inventory"] is None
    del data.branches["B003"]["inventory"]
    assert validation.peek_inventory("B003") == {} and "inventory" not in data.branches["B003"]
    data.branches["B001"]["inventory"] = ["not", "a", "dict"]
    assert validation.peek_inventory("B001") == {} and data.branches["B001"]["inventory"] == ["not", "a", "dict"]
    assert validation.peek_inventory("NOPE") == {}
    data.branches.clear()
    data.branches.update(copy.deepcopy(before))


def test_peek_inventory_mutating_result_does_not_affect_stored_data():
    live = validation.peek_inventory("B001")
    live["P001"] = 999
    assert data.branches["B001"]["inventory"]["P001"] == 50


def test_is_valid_history_entry_requires_real_branch_product_and_positive_quantity():
    good = {"status": "SUCCESS", "branch": "B001", "product": "P001", "quantity": 3}
    assert validation.is_valid_history_entry(good)
    for bad in (
        {**good, "status": "REJECTED"},
        {**good, "quantity": -5},
        {**good, "quantity": 0},
        {**good, "quantity": "5"},
        {**good, "quantity": True},
        {**good, "branch": "B999"},
        {**good, "product": "P999"},
        None, "junk", 5,
    ):
        assert not validation.is_valid_history_entry(bad), bad


def test_total_quantity_filters_and_ignores_bad_entries():
    history = process_all([sale(id="A", quantity=3), sale(id="B", quantity=4, branch="B002"),
                           sale(id="C", quantity=999)])
    assert validation.total_quantity(history, type="sale") == 7
    assert validation.total_quantity(history, type="sale", branch="B002") == 4
    assert validation.total_quantity(history, type="purchase") == 0
    assert validation.total_quantity([]) == 0
    junk = [None, "x", {"status": "SUCCESS", "quantity": "5"}, {"status": "SUCCESS", "quantity": True}]
    assert validation.total_quantity(junk) == 0


def test_total_quantity_rejects_negative_and_forged_reference_history():
    history = [{"id": "F1", "type": "customer_return", "branch": "B001", "product": "P001",
                "quantity": -100, "status": "SUCCESS", "reason": "OK"}]
    assert validation.total_quantity(history, type="customer_return") == 0
    history = [{"id": "F2", "type": "sale", "branch": "B999", "product": "P001",
                "quantity": 50, "status": "SUCCESS", "reason": "OK"}]
    assert validation.total_quantity(history, type="sale") == 0
    history = [{"id": "F3", "type": "sale", "branch": "B001", "product": "P999",
                "quantity": 50, "status": "SUCCESS", "reason": "OK"}]
    assert validation.total_quantity(history, type="sale") == 0


def test_return_limit_cannot_be_inflated_by_forged_negative_return_in_history():
    history = process_all([sale(id="S1", quantity=5)])
    history.append({"id": "FAKE", "type": "customer_return", "branch": "B001", "product": "P001",
                     "quantity": -100, "status": "SUCCESS", "reason": "OK"})
    result = process_transaction(sale(id="R1", type="customer_return", quantity=50), history)
    assert_rejected(result, "sold 5", "already returned 0", "remaining 5", "requested 50")
    assert stock("B001", "P001") == 45


def test_run_checks_order_and_short_circuit():
    calls = []

    def ok(txn, history):
        calls.append("ok")
        return True, ""

    def fail(txn, history):
        calls.append("fail")
        return False, "boom"

    def never(txn, history):
        calls.append("never")
        return True, ""

    assert validation.run_checks({}, [], ok, fail, never) == (False, "boom")
    assert calls == ["ok", "fail"]
    assert validation.run_checks({}, []) == (True, "")


def test_validate_transaction_accepts_valid_and_rejects_non_dict_and_bad_history():
    assert validation.validate_transaction(sale(), []) == (True, "")
    assert validation.validate_transaction("x", [])[0] is False
    ok, reason = validation.validate_transaction(sale(), None)
    assert not ok and "History must be a list" in reason


def test_check_required_fields():
    assert validation.check_required_fields(sale(), []) == (True, "")
    ok, reason = validation.check_required_fields({"type": "sale"}, [])
    assert not ok and "id" in reason and "quantity" in reason
    ok, reason = validation.check_required_fields({"id": "1", "type": "transfer", "product": "P001", "quantity": 1}, [])
    assert not ok and "from_branch" in reason and "to_branch" in reason
    assert validation.check_required_fields({"id": "1", "type": ["sale"]}, [])[0]
    assert not validation.check_required_fields({"id": "1"}, [])[0]


def test_check_field_types():
    assert validation.check_field_types(sale(), []) == (True, "")
    for bad in ("", "   ", 5, None, ["a"], "a" * 65, "line\nbreak", "tab\there", "\x1b[0m", "nul\x00"):
        assert not validation.check_field_types(sale(id=bad), [])[0], repr(bad)
    assert validation.check_field_types(sale(id="a" * 64), []) == (True, "")


def test_check_duplicate_id_is_case_and_space_insensitive():
    history = process_all([sale(id="T001")])
    for same in ("T001", "t001", " T001", "T001  ", " t001 "):
        ok, reason = validation.check_duplicate_id(sale(id=same), history)
        assert not ok and "Duplicate" in reason, same
    assert validation.check_duplicate_id(sale(id="T002"), history)[0]
    assert validation.check_duplicate_id(sale(id="T002"), [None, "x", {"id": ["l"]}])[0]


def test_check_valid_type():
    assert validation.check_valid_type(sale(), [])[0]
    for t in validation.VALID_TYPES:
        assert validation.check_valid_type(sale(type=t), [])[0]
    for bad in ("Sale", "SALE", "sale ", "refund", ""):
        assert not validation.check_valid_type(sale(type=bad), [])[0], bad


def test_check_valid_quantity_boundaries():
    assert validation.check_valid_quantity(sale(quantity=1), [])[0]
    assert validation.check_valid_quantity(sale(quantity=MAX_Q), [])[0]
    ok, reason = validation.check_valid_quantity(sale(quantity=MAX_Q + 1), [])
    assert not ok and "too large" in reason
    assert not validation.check_valid_quantity(sale(quantity=10 ** 30), [])[0]
    assert "zero" in validation.check_valid_quantity(sale(quantity=0), [])[1]
    assert "negative" in validation.check_valid_quantity(sale(quantity=-1), [])[1]
    bad_quantities: list = [1.0, math.nan, math.inf, "5", None, True, [], {}]
    for bad in bad_quantities:
        assert not validation.check_valid_quantity(sale(quantity=bad), [])[0], bad


def test_check_valid_branches():
    assert validation.check_valid_branches(sale(), [])[0]
    assert validation.check_valid_branches(transfer(), [])[0]
    assert "Invalid branch" in validation.check_valid_branches(sale(branch="B999"), [])[1]
    assert "Invalid branch" in validation.check_valid_branches(transfer(from_branch="B999"), [])[1]
    assert "Invalid branch" in validation.check_valid_branches(transfer(to_branch="B999"), [])[1]
    data.branches["B666"] = None
    assert "corrupt" in validation.check_valid_branches(sale(branch="B666"), [])[1]


def test_check_valid_product():
    assert validation.check_valid_product(sale(), [])[0]
    assert "Invalid product" in validation.check_valid_product(sale(product="P999"), [])[1]
    data.products["P666"] = "garbage"
    assert "corrupt" in validation.check_valid_product(sale(product="P666"), [])[1]


def test_current_stock_helper():
    assert validation._current_stock({"P001": 5}, "P001") == 5
    assert validation._current_stock({}, "P001") == 0
    for bad in (-1, "5", 2.5, None, True):
        assert validation._current_stock({"P001": bad}, "P001") is None, bad


def test_check_sufficient_stock():
    inv = {"P001": 10}
    assert validation.check_sufficient_stock(sale(quantity=10), inv)[0]
    ok, reason = validation.check_sufficient_stock(sale(quantity=11), inv)
    assert not ok and "available 10" in reason and "requested 11" in reason
    assert "available 0" in validation.check_sufficient_stock(sale(product="P002"), inv)[1]
    for bad in (-5, "x", 2.5):
        assert "corrupt" in validation.check_sufficient_stock(sale(), {"P001": bad})[1]


def test_check_room_for_stock():
    assert validation.check_room_for_stock(sale(quantity=5), {"P001": MAX_S - 5})[0]
    ok, reason = validation.check_room_for_stock(sale(quantity=6), {"P001": MAX_S - 5})
    assert not ok and "Stock limit exceeded" in reason
    assert "corrupt" in validation.check_room_for_stock(sale(), {"P001": "x"})[1]


def test_check_transfer_branches_differ():
    assert validation.check_transfer_branches_differ(transfer())[0]
    assert not validation.check_transfer_branches_differ(transfer(to_branch="B001"))[0]


def test_check_return_within_limit():
    history = process_all([sale(id="S", quantity=5), sale(id="R", type="customer_return", quantity=2)])
    assert validation.check_return_within_limit(sale(type="customer_return", quantity=3), history)[0]
    ok, reason = validation.check_return_within_limit(sale(type="customer_return", quantity=4), history)
    assert not ok and "remaining 3" in reason
    assert not validation.check_return_within_limit(sale(type="customer_return"), [])[0]


def test_type_specific_checks_directly():
    assert validation._check_purchase(sale(type="purchase"), [])[0]
    assert validation._check_purchase(sale(type="purchase", quantity=MAX_Q), [])[0]
    data.branches["B001"]["inventory"]["P001"] = MAX_S
    assert "Stock limit" in validation._check_purchase(sale(type="purchase"), [])[1]
    reset_data()
    assert "sold 0" in validation._check_customer_return(sale(type="customer_return"), [])[1]
    history = process_all([sale(id="S", quantity=1)])
    assert validation._check_customer_return(sale(id="R", type="customer_return"), history)[0]
    data.branches["B001"]["inventory"]["P001"] = MAX_S
    assert "Stock limit" in validation._check_customer_return(sale(id="R", type="customer_return"), history)[1]
    reset_data()
    assert validation._check_stock_in_branch(sale(quantity=50), [])[0]
    assert not validation._check_stock_in_branch(sale(quantity=51), [])[0]
    assert validation._check_transfer(transfer(), [])[0]
    assert "differ" in validation._check_transfer(transfer(to_branch="B001"), [])[1]
    assert "Insufficient" in validation._check_transfer(transfer(quantity=51), [])[1]
    data.branches["B002"]["inventory"]["P001"] = MAX_S
    assert "Stock limit" in validation._check_transfer(transfer(), [])[1]


def test_type_checks_table_covers_every_valid_type():
    assert set(validation.TYPE_CHECKS) == validation.VALID_TYPES == set(txmod._HANDLERS)


def test_build_result_adds_status_and_reason_and_extras():
    result = txmod.build_result({"id": "1", "status": "FORGED"}, "REJECTED", "why", note="n")
    assert result == {"id": "1", "note": "n", "status": "REJECTED", "reason": "why"}
    assert txmod.build_result("junk", "REJECTED", "x")["raw"] == "'junk'"
    assert len(txmod.build_result("z" * 5000, "REJECTED", "x")["raw"]) <= 210


def test_build_result_does_not_mutate_input():
    original = sale()
    copy_before = dict(original)
    txmod.build_result(original, "SUCCESS", "OK")
    assert original == copy_before


def test_process_transaction_success_and_input_untouched():
    txn = sale(quantity=2)
    before = dict(txn)
    result = process_transaction(txn, [])
    assert result["status"] == "SUCCESS" and result["reason"] == "OK" and txn == before


def test_process_transaction_bad_history_is_rejected_not_crashing():
    assert process_transaction(sale(), None)["status"] == "REJECTED"
    assert process_transaction(sale(), "history")["status"] == "REJECTED"
    assert stock("B001", "P001") == 50


def test_process_transaction_catches_validator_crash():
    original = validation.TYPE_CHECKS["sale"]

    def explode(txn, history):
        raise RuntimeError("boom")

    validation.TYPE_CHECKS["sale"] = explode
    try:
        result = process_transaction(sale(), [])
    finally:
        validation.TYPE_CHECKS["sale"] = original
    assert_rejected(result, "Validation error", "boom")
    assert stock("B001", "P001") == 50


def test_rollback_restores_both_branches_when_second_step_fails():
    real = txmod._adjust_stock
    calls = []

    def flaky(branch_id, product_id, delta):
        calls.append(branch_id)
        if len(calls) == 2:
            raise RuntimeError("disk on fire")
        return real(branch_id, product_id, delta)

    txmod._adjust_stock = flaky
    try:
        before = all_stock()
        result = run(transfer(quantity=10))
    finally:
        txmod._adjust_stock = real
    assert_rejected(result, "Rolled back", "disk on fire")
    assert all_stock() == before and calls == ["B001", "B002"]


def test_process_all_returns_given_history_and_skips_non_lists():
    existing: list = []
    assert process_all([sale(id="A")], existing) is existing and len(existing) == 1
    assert process_all("not a list") == [] and process_all(42) == [] and process_all({"a": 1}) == []


def test_process_all_with_mixed_garbage_never_crashes():
    garbage = [None, 1, "s", [], {}, sale(id="OK1"), {"id": "x", "type": "sale"}, sale(id="OK1")]
    history = process_all(garbage)
    assert len(history) == len(garbage)
    assert [h["status"] for h in history].count("SUCCESS") == 1


def test_process_purchase():
    txmod.process_purchase(sale(type="purchase", quantity=4))
    assert stock("B001", "P001") == 54


def test_process_sale():
    txmod.process_sale(sale(quantity=4))
    assert stock("B001", "P001") == 46


def test_process_customer_return():
    txmod.process_customer_return(sale(type="customer_return", quantity=4))
    assert stock("B001", "P001") == 54


def test_process_supplier_return():
    txmod.process_supplier_return(sale(type="supplier_return", quantity=4))
    assert stock("B001", "P001") == 46


def test_transfer_stock_function():
    txmod.transfer_stock(transfer(quantity=4))
    assert stock("B001", "P001") == 46 and stock("B002", "P001") == 34


def test_affected_branches():
    assert txmod._affected_branches(sale()) == ["B001"]
    assert txmod._affected_branches(transfer()) == ["B001", "B002"]


def test_adjust_stock_is_the_last_line_of_defence():
    for delta, expected in ((-51, "would become"), (MAX_S, "would exceed")):
        try:
            txmod._adjust_stock("B001", "P001", delta)
            raise AssertionError("expected ValueError")
        except ValueError as error:
            assert expected in str(error)
    assert stock("B001", "P001") == 50
    for bad in ("x", -3, 2.5, None, True):
        data.branches["B001"]["inventory"]["P001"] = bad
        try:
            txmod._adjust_stock("B001", "P001", 1)
            raise AssertionError(f"expected ValueError for {bad!r}")
        except ValueError as error:
            assert "corrupt" in str(error)
    txmod._adjust_stock("B001", "P009", 3)
    assert data.branches["B001"]["inventory"]["P009"] == 3


def test_huge_quantity_rejected_everywhere():
    before = all_stock()
    for kind in ("purchase", "sale", "customer_return", "supplier_return"):
        assert_rejected(run(sale(type=kind, quantity=10 ** 30)), "too large")
    assert_rejected(run(transfer(quantity=10 ** 30)), "too large")
    assert_rejected(run(sale(quantity=MAX_Q + 1)), "too large")
    assert all_stock() == before


def test_stock_ceiling_blocks_purchase_return_and_transfer_into_full_branch():
    data.branches["B001"]["inventory"]["P001"] = MAX_S - 1
    assert_rejected(run(sale(type="purchase", quantity=2)), "Stock limit exceeded")
    assert run(sale(type="purchase", quantity=1))["status"] == "SUCCESS"
    assert stock("B001", "P001") == MAX_S
    assert_rejected(run(transfer(from_branch="B002", to_branch="B001")), "Stock limit exceeded")
    process_all([sale(id="S", branch="B002", quantity=1)])
    assert stock("B002", "P001") == 29


def test_log_injection_is_neutralised():
    nasty = "T1\nT999  SUCCESS   sale   OK"
    result = run(sale(id=nasty))
    assert_rejected(result, "Invalid value")
    assert "\n" not in result["reason"]
    text = capture(dashboard.print_reports, [result], {})
    assert not any(line.startswith("T999") for line in text.splitlines())
    esc = run(sale(branch="\x1b[2J\x1b[31m"))
    assert "\x1b" not in esc["reason"]
    assert "\x1b" not in capture(dashboard.print_reports, [esc], {})


def test_id_variants_cannot_bypass_duplicate_detection():
    history = process_all([sale(id="T100")])
    for variant in ("t100", " T100", "T100 ", "T100\t"):
        assert process_transaction(sale(id=variant), history)["status"] == "REJECTED", variant
    assert stock("B001", "P001") == 49


def test_corrupt_stock_values_never_make_sales_succeed():
    for bad in ("100", -5, 2.5, None, [1], float("nan")):
        data.branches["B001"]["inventory"]["P001"] = bad
        for kind in ("sale", "supplier_return"):
            assert run(sale(type=kind))["status"] == "REJECTED", (bad, kind)
        assert run(sale(type="purchase"))["status"] == "REJECTED", bad
        assert run(transfer())["status"] == "REJECTED", bad


def test_nothing_ever_goes_negative_under_random_stress():
    rng = random.Random(1234)
    kinds = ["purchase", "sale", "customer_return", "supplier_return", "transfer"]
    junk = [0, -1, -10 ** 9, 1, 3, 7, 50, 51, 10 ** 12, 1.5, "2", None, True]
    txns = []
    for n in range(1500):
        kind = rng.choice(kinds + ["bogus"])
        txn = {"id": f"R{n}", "type": kind, "product": rng.choice(["P001", "P002", "P003", "P004", "PX"]),
               "quantity": rng.choice(junk)}
        if kind == "transfer":
            txn["from_branch"], txn["to_branch"] = rng.choice(["B001", "B002", "B003", "BX"]), rng.choice(["B001", "B002", "B003"])
        else:
            txn["branch"] = rng.choice(["B001", "B002", "B003", "BX"])
        if rng.random() < 0.05:
            txn.pop(rng.choice(list(txn)))
        txns.append(txn)
    history = process_all(txns)
    assert len(history) == 1500
    for inventory in all_stock().values():
        for qty in inventory.values():
            assert validation.is_int(qty) and 0 <= qty <= MAX_S
    ok = [h for h in history if h["status"] == "SUCCESS"]
    assert ok and all(h["reason"] == "OK" for h in ok)
    assert all(h["reason"] and h["reason"] != "OK" for h in history if h["status"] == "REJECTED")


def test_total_units_conserved_by_transfers():
    before = reports.total_units()
    process_all([transfer(id=f"X{n}", quantity=n + 1) for n in range(5)])
    assert reports.total_units() == before


def test_many_transactions_run_in_reasonable_time():
    txns = [sale(id=f"P{n}", type="purchase", quantity=1) for n in range(1500)]
    started = time.time()
    history = process_all(txns)
    assert time.time() - started < 10
    assert all(h["status"] == "SUCCESS" for h in history) and stock("B001", "P001") == 1550


def test_usable_products_drops_negative_nan_inf_and_non_dict():
    data.products["N1"] = {"name": "neg", "category": "c", "price": -1, "cost": 1, "reorder_level": 1}
    data.products["N2"] = {"name": "nan", "category": "c", "price": float("nan"), "cost": 1, "reorder_level": 1}
    data.products["N3"] = {"name": "inf", "category": "c", "price": 1, "cost": float("inf"), "reorder_level": 1}
    data.products["N4"] = {"name": "neglvl", "category": "c", "price": 1, "cost": 1, "reorder_level": -2}
    data.products["N5"] = "text"
    data.products["N6"] = {"name": "bool", "category": "c", "price": True, "cost": 1, "reorder_level": 1}
    data.products["N7"] = {"name": "missing", "category": "c", "price": 1}
    data.products["OK"] = {"name": "fine", "category": "c", "price": 0, "cost": 0, "reorder_level": 0}
    assert set(reports.usable_products()) == {"P001", "P002", "P003", "P004", "OK"}


def test_negative_price_cannot_distort_valuation_or_sales():
    data.products["P001"]["price"] = -100
    assert "P001" not in reports.usable_products()
    assert reports.calculate_branch_value("B001")["sales_value"] == 20 * 250 + 15 * 300 + 100 * 50
    history = process_all([sale(id="S", quantity=2)])
    assert reports.generate_sales_report(history)["total_revenue"] == 0


def test_overflow_and_huge_prices_are_excluded_not_crashing():
    data.products["P001"]["price"] = 10 ** 400
    assert "P001" not in reports.usable_products()
    assert reports.calculate_branch_value("B001") == {"cost_value": 9100, "sales_value": 14500, "profit": 5400}
    data.products["P002"]["price"] = 1e308
    data.products["P002"]["cost"] = 1e308
    assert "P002" not in reports.usable_products()
    valuation = reports.calculate_stock_value()
    for value in valuation["company"].values():
        assert math.isfinite(value)


def test_clean_inventory():
    catalog = reports.usable_products()
    data.branches["B001"]["inventory"].update({"P999": 5, "P002": -1, "P003": "x", "P004": MAX_S + 1})
    assert reports.clean_inventory("B001", catalog) == {"P001": 50}
    assert reports.clean_inventory("NOPE", catalog) == {}
    data.branches["B002"]["inventory"] = []
    assert reports.clean_inventory("B002", catalog) == {}
    data.branches["B003"] = "str"
    assert reports.clean_inventory("B003", catalog) == {}


def test_corrupt_stock_products_flags_known_products_with_bad_values_only():
    catalog = reports.usable_products()
    data.branches["B001"]["inventory"].update({"P999": 5, "P002": -1, "P003": "x", "P004": MAX_S + 1})
    assert reports.corrupt_stock_products("B001", catalog) == {"P002", "P003", "P004"}
    assert reports.corrupt_stock_products("NOPE", catalog) == set()
    data.branches["B002"]["inventory"] = []
    assert reports.corrupt_stock_products("B002", catalog) == set()
    data.branches["B003"] = "str"
    assert reports.corrupt_stock_products("B003", catalog) == set()


def test_check_data_integrity_messages_are_single_line():
    data.branches["B001"]["inventory"]["bad\nid"] = 3
    data.branches["B002"]["inventory"] = "oops"
    data.branches["B003"]["inventory"]["P001"] = MAX_S + 1
    data.products["P010"] = {"name": "x", "category": "c", "price": -1, "cost": 1, "reorder_level": 1}
    problems = reports.check_data_integrity()
    assert len(problems) == 4 and all("\n" not in p for p in problems)
    assert any("invalid" in p for p in problems)


def test_total_units():
    assert reports.total_units() == 580
    data.branches["B001"]["inventory"]["P001"] = -9
    assert reports.total_units() == 530
    data.branches.clear()
    assert reports.total_units() == 0


def batch_problem(record, seen):
    return reports._batch_problem(record, seen) or ""


def test_batch_problem_each_branch():
    seen = {"DUP"}
    ok = batch(batch="N")
    assert reports._batch_problem(ok, seen) is None
    expectations = {
        "record is not a dictionary": "x",
        "missing field": without(ok, "branch"),
        "invalid batch id": batch(batch="  "),
        "duplicate": batch(batch="DUP"),
        "unknown product": batch(product="PX"),
        "unknown branch": batch(branch="BX"),
        "quantity must be": batch(quantity=0),
    }
    for text, record in expectations.items():
        assert text in batch_problem(record, seen), text
    assert "quantity must be" in batch_problem(batch(quantity=MAX_S + 1), seen)
    assert "quantity must be" in batch_problem(batch(quantity=-1), seen)
    assert "expiry_days" in batch_problem(batch(expiry_days="3"), seen)
    assert "expiry_days" in batch_problem(batch(expiry_days=2.5), seen)
    assert reports._batch_problem(batch(expiry_days=-100), seen) is None


def test_expiry_issue_messages_cannot_inject_newlines():
    data.batches[:] = [batch(batch="evil\nFAKE LINE", product="PX")]
    issues = reports.generate_expiry_report()[1]
    assert len(issues) == 1 and "\n" not in issues[0]


def test_batch_id_with_control_characters_is_rejected_not_leaked():
    data.batches[:] = [batch(batch="BAT\x1b[31mX\ninjected")]
    report, issues = reports.generate_expiry_report()
    assert report == {}
    assert len(issues) == 1 and "invalid batch id" in issues[0]
    assert "\n" not in issues[0] and "\x1b" not in issues[0]


def test_batch_id_too_long_is_rejected():
    data.batches[:] = [batch(batch="X" * 65)]
    assert "invalid batch id" in batch_problem(data.batches[0], set())


def test_expiry_report_groups_multiple_branches_and_keeps_order():
    data.batches[:] = [batch(batch="A", branch="B002"), batch(batch="B", branch="B001"), batch(batch="C", branch="B002")]
    report, issues = reports.generate_expiry_report()
    assert issues == [] and [b["batch"] for b in report["B002"]] == ["A", "C"] and next(iter(report["B001"]))["batch"] == "B"


def test_reorder_report_exact_threshold_and_only_flagged_branches():
    data.branches["B003"]["inventory"].update({"P004": 20, "P001": 71})
    report = reports.generate_reorder_report()
    assert list(report) == ["B003"] and report["B003"] == [{"product": "P004", "current_stock": 20, "reorder_level": 20}]
    data.branches["B003"]["inventory"]["P004"] = 0
    assert reports.generate_reorder_report()["B003"][0]["current_stock"] == 0
    data.branches.clear()
    assert reports.generate_reorder_report() == {}


def test_calculate_branch_value_unknown_branch_is_zero():
    assert reports.calculate_branch_value("NOPE") == {"cost_value": 0, "sales_value": 0, "profit": 0}


def test_calculate_stock_value_company_equals_sum_of_branches():
    result = reports.calculate_stock_value()
    for key in reports.VALUE_KEYS:
        assert result["company"][key] == sum(v[key] for v in result["branches"].values())
    assert result["company"]["cost_value"] == 41050
    assert result["company"]["profit"] == result["company"]["sales_value"] - result["company"]["cost_value"]


def test_top_helper_ties_empty_and_min():
    assert reports._top({}) is None and reports._top({"a": 0, "b": 0}) is None
    assert reports._top({"a": 1, "b": 5, "c": 3}) == "b"
    assert reports._top({"a": 1, "b": 5, "c": 3}, min) == "a"
    assert reports._top({"a": 5, "b": 5}) == "a"
    assert reports._top({"a": -5, "b": -1}) == "b"


def test_sales_report_survives_forged_history():
    forged = [
        {"status": "SUCCESS", "type": "sale", "product": "P001", "branch": ["x"], "quantity": 1},
        {"status": "SUCCESS", "type": "sale", "product": "P001", "branch": "B001", "quantity": "5"},
        {"status": "SUCCESS", "type": "sale", "product": ["P001"], "branch": "B001", "quantity": 5},
        {"status": "SUCCESS", "type": ["sale"], "product": "P001", "branch": "B001", "quantity": 5},
        {"status": "SUCCESS", "type": "sale", "product": "P001", "branch": "B001", "quantity": True},
        {"status": "SUCCESS", "type": "sale", "product": "P001", "branch": "B001", "quantity": 1.5},
    ]
    assert reports.generate_sales_report(forged)["total_units_sold"] == 0


def test_sales_report_rejects_unknown_branch_and_negative_quantity():
    forged = [{"status": "SUCCESS", "type": "sale", "product": "P001", "branch": "B999", "quantity": 1000}]
    result = reports.generate_sales_report(forged)
    assert result["total_revenue"] == 0 and result["revenue_by_branch"] == {"B001": 0, "B002": 0, "B003": 0}
    assert result["highest_revenue_branch"] is None
    forged = [{"status": "SUCCESS", "type": "customer_return", "product": "P001", "branch": "B001", "quantity": -100}]
    assert reports.generate_sales_report(forged)["units_by_product"]["P001"] == 0


def test_sales_report_per_product_and_branch_maps():
    history = process_all([sale(id="A", quantity=2), sale(id="B", product="P002", branch="B002", quantity=3)])
    result = reports.generate_sales_report(history)
    assert result["units_by_product"]["P001"] == 2 and result["revenue_by_product"]["P002"] == 750
    assert result["cost_by_product"]["P002"] == 540 and result["profit_by_product"]["P002"] == 210
    assert result["revenue_by_branch"]["B002"] == 750
    assert result["highest_revenue_product"] == "P002" and result["highest_profit_product"] == "P002"
    assert result["best_selling_product"] == "P002" and result["worst_selling_product"] == "P003"


def test_reconcile_status_function():
    assert reports.reconcile_status(5, 5) == "MATCHED"
    assert reports.reconcile_status(5, 4) == "SHORTAGE"
    assert reports.reconcile_status(5, 6) == "EXCESS"
    assert reports.reconcile_status(0, 0) == "MATCHED"


def test_reconcile_inventory_rejects_negative_and_huge_counts():
    report, issues = reports.reconcile_inventory({"B001": {"P001": -1, "P002": MAX_S + 1, "P003": 15}})
    assert list(report["B001"]) == ["P003"] and sum("invalid count" in i for i in issues) == 2


def test_reconcile_inventory_zero_counts_and_unlisted_system_stock():
    report = reports.reconcile_inventory({"B001": {"P001": 0}})[0]
    assert report["B001"]["P001"] == {"system": 50, "physical": 0, "difference": -50, "status": "SHORTAGE"}
    report = reports.reconcile_inventory({"B001": {}})[0]
    assert report == {"B001": {}}


def test_reconcile_inventory_empty_system_inventory():
    data.branches["B001"]["inventory"] = {}
    report, issues = reports.reconcile_inventory({"B001": {"P001": 4}})
    assert report["B001"]["P001"]["status"] == "EXCESS"
    assert all("was not counted" in issue for issue in issues)


def test_reconcile_inventory_corrupt_system_stock_is_flagged_not_matched():
    data.branches["B001"]["inventory"]["P001"] = "corrupt"
    report, issues = reports.reconcile_inventory({"B001": {"P001": 0}})
    assert "P001" not in report["B001"]
    assert any("corrupt" in issue and "P001" in issue for issue in issues)
    assert not any("not counted" in issue and "P001" in issue for issue in issues)


def test_print_section_format():
    text = capture(dashboard.print_section, "Title", "line 1", "line 2")
    assert text == "\nTitle\n" + "-" * 25 + "\nline 1\nline 2\n"
    assert capture(dashboard.print_section, "Only title") == "\nOnly title\n" + "-" * 25 + "\n"


def test_name_helper():
    assert dashboard._name(data.products, "P001") == "Panadol"
    assert dashboard._name(data.products, None) == "N/A" and dashboard._name(data.products, "") == "N/A"
    assert dashboard._name(data.products, "UNKNOWN") == "UNKNOWN"
    data.products["P8"] = "not a dict"
    assert dashboard._name(data.products, "P8") == "P8"
    data.products["P9"] = {"name": "Bad\nName"}
    assert "\n" not in dashboard._name(data.products, "P9")


def test_money_formatter_edge_values():
    money = dashboard.make_money_formatter()
    assert money(0) == "$0.00" and money(1234567) == "$1,234,567.00" and money(1.5) == "$1.50"
    assert money(-5) == "-$5.00" and money(-0.001) == "$0.00"
    assert money(float("nan")) == "N/A" and money(float("inf")) == "N/A" and money(None) == "N/A" and money(True) == "N/A"
    assert dashboard.make_money_formatter("EUR ")(10) == "EUR 10.00"


def test_print_reports_sections_and_log_lines():
    history = process_all(data.transactions + data.demo_transactions)
    text = capture(dashboard.print_reports, history, data.physical_stock)
    for heading in ("DETAILED REPORTS", "Transaction Log", "Expiry Report", "Reorder Report", "Stock Valuation",
                    "Sales Analytics", "Reconciliation"):
        assert heading in text, heading
    assert "T006  REJECTED  customer_return" in text and "remaining 3" in text


def test_print_reports_shows_data_warnings_and_tolerates_junk_history():
    data.products["PBAD"] = {"name": "bad", "category": "c", "price": -1, "cost": 1, "reorder_level": 1}
    text = capture(dashboard.print_reports, [None, "x", 5, {"id": "A", "status": "SUCCESS"}], {})
    assert "Data Warnings" in text and "PBAD" in text


def test_dashboard_has_every_required_heading_in_order():
    text = capture(dashboard.generate_inventory_dashboard, process_all(data.transactions), data.physical_stock)
    order = ["INVENTORY MANAGEMENT DASHBOARD", "Branches: 3", "Products: 4", "Transactions", "Processed:", "Successful:",
             "Rejected:", "Inventory", "Total Units:", "Inventory Cost Value:", "Potential Sales Value:",
             "Potential Profit:", "Sales", "Revenue:", "Cost:", "Gross Profit:", "Top Product:", "Top Branch:",
             "Stock Alerts", "Low Stock Products:", "Critical Expiry Batches:", "Expired Batches:",
             "Reconciliation", "Matched:", "Shortages:", "Excess:"]
    position = 0
    for item in order:
        found = text.find(item, position)
        assert found >= 0, item
        position = found


def test_dashboard_counts_expired_and_critical_batches():
    data.batches[:] = [batch(batch="E1", expiry_days=0), batch(batch="E2", expiry_days=-3),
                       batch(batch="C1", expiry_days=7), batch(batch="S1", expiry_days=31)]
    text = capture(dashboard.generate_inventory_dashboard, [], {})
    assert "Expired Batches: 2" in text and "Critical Expiry Batches: 1" in text


def test_main_runs_and_prints_everything():
    text = capture(main_module.main)
    assert "DETAILED REPORTS" in text and "INVENTORY MANAGEMENT DASHBOARD" in text
    assert "Processed: 14" in text and "Successful: 6" in text and "Rejected: 8" in text


def test_main_script_runs_as_a_program():
    folder = os.path.dirname(os.path.abspath(__file__))
    done = subprocess.run([sys.executable, "main.py"], cwd=folder, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0 and done.stderr == ""
    assert "INVENTORY MANAGEMENT DASHBOARD" in done.stdout


def test_spec_examples_end_to_end():
    history = process_all(data.transactions)
    result = process_transaction({"id": "T004", "type": "transfer", "from_branch": "B001", "to_branch": "B002",
                                  "product": "P001", "quantity": 10}, history)
    assert result["status"] == "SUCCESS" and stock("B001", "P001") == 35 and stock("B002", "P001") == 40
    reset_data()
    history = process_all([sale(id="S", quantity=5), sale(id="R1", type="customer_return", quantity=2)])
    result = process_transaction(sale(id="R2", type="customer_return", quantity=4), history)
    assert_rejected(result, "sold 5", "already returned 2", "remaining 3", "requested 4")


def test_negative_history_quantity_cannot_raise_return_limit():
    history = history_with(sale(id="S1", quantity=5))
    history.append({"id": "FORGED", "type": "customer_return", "branch": "B001", "product": "P001",
                    "quantity": -100, "status": "SUCCESS", "reason": "OK"})
    assert_rejected(process_transaction(sale(id="R1", type="customer_return", quantity=50), history),
                    "sold 5", "remaining 5", "requested 50")
    report = reports.generate_sales_report(history)
    assert report["total_units_sold"] == 5 and report["total_revenue"] == 500


def test_history_for_unknown_branch_or_product_is_ignored_by_reports_and_limits():
    history = history_with(sale(id="S1", quantity=2))
    history.append({"id": "G1", "type": "sale", "branch": "B999", "product": "P001", "quantity": 500,
                    "status": "SUCCESS", "reason": "OK"})
    history.append({"id": "G2", "type": "sale", "branch": "B001", "product": "P999", "quantity": 500,
                    "status": "SUCCESS", "reason": "OK"})
    history.append({"id": "G3", "type": "sale", "branch": ["B001"], "product": {"x": 1}, "quantity": 5,
                    "status": "SUCCESS", "reason": "OK"})
    report = reports.generate_sales_report(history)
    assert report["total_units_sold"] == 2 and report["highest_revenue_branch"] == "B001"
    assert "B999" not in report["revenue_by_branch"]
    assert total_quantity(history, type="sale") == 2


def test_history_quantity_above_maximum_is_ignored_and_cannot_overflow_reports():
    data.products["P001"]["price"] = 100.5
    history = [{"id": "G", "type": "sale", "branch": "B001", "product": "P001", "quantity": 10 ** 400,
                "status": "SUCCESS", "reason": "OK"}]
    assert reports.generate_sales_report(history)["total_units_sold"] == 0
    assert total_quantity(history) == 0


def test_corrupt_system_stock_is_not_reported_as_matched():
    data.branches["B001"]["inventory"]["P001"] = "corrupt"
    report, issues = reports.reconcile_inventory({"B001": {"P001": 0}})
    assert "P001" not in report["B001"]
    assert any("corrupt" in issue for issue in issues)
    text = capture(dashboard.generate_inventory_dashboard, [], {"B001": {"P001": 0}})
    assert "Matched: 0" in text


def test_missing_system_stock_still_reconciles_as_zero():
    del data.branches["B001"]["inventory"]["P001"]
    report, issues = reports.reconcile_inventory({"B001": {"P001": 0}})
    assert report["B001"]["P001"]["status"] == "MATCHED" and not any("P001" in i for i in issues)


def test_rejected_transaction_never_overwrites_malformed_inventory():
    malformed = [("P001", 50)]
    data.branches["B001"]["inventory"] = malformed
    before = copy.deepcopy(data.branches)
    for txn in (sale(), sale(type="purchase"), sale(type="customer_return"), sale(type="supplier_return"),
                transfer(), transfer(from_branch="B002", to_branch="B001")):
        result = run(txn)
        assert result["status"] == "REJECTED" and "corrupt" in result["reason"], result
        assert data.branches == before
    assert data.branches["B001"]["inventory"] is malformed


def test_validation_does_not_modify_branch_state():
    data.branches["B002"].pop("inventory")
    before = copy.deepcopy(data.branches)
    for txn in (sale(branch="B002"), sale(type="purchase", branch="B002", quantity=10 ** 9),
                sale(type="customer_return", branch="B002")):
        assert validate_transaction(txn, [])[0] is False
        assert data.branches == before


def test_batch_id_with_control_characters_is_skipped_and_never_printed():
    data.batches[:] = [batch(batch="BAT\n\x1b[31mFAKE"), batch(batch="OK1")]
    report, issues = reports.generate_expiry_report()
    assert [b["batch"] for rows in report.values() for b in rows] == ["OK1"]
    assert len(issues) == 1 and "\x1b" not in issues[0] and "\n" not in issues[0]
    text = capture(dashboard.print_reports, [], {})
    assert "\x1b" not in text and "FAKE\n" not in text


def test_batch_id_too_long_or_blank_is_skipped():
    data.batches[:] = [batch(batch="X" * 65), batch(batch="   "), batch(batch=""), batch(batch=5), batch(batch="OK")]
    report, issues = reports.generate_expiry_report()
    assert [b["batch"] for rows in report.values() for b in rows] == ["OK"] and len(issues) == 4


def test_batch_expiry_days_out_of_range_is_skipped():
    data.batches[:] = [batch(batch="A", expiry_days=10 ** 9), batch(batch="B", expiry_days=-10 ** 9), batch(batch="C")]
    report, issues = reports.generate_expiry_report()
    assert [b["batch"] for rows in report.values() for b in rows] == ["C"] and len(issues) == 2


def test_product_name_and_category_must_be_text():
    data.products["P001"]["name"] = 5
    data.products["P002"]["category"] = "  "
    assert set(reports.usable_products()) == {"P003", "P004"}
    assert len(reports.check_data_integrity()) == 2


def test_process_all_with_invalid_history_returns_controlled_rejections():
    for bad in ({}, "text", 5, ()):
        before = all_stock()
        results = process_all([sale(id="A"), sale(id="B")], bad)
        assert [r["status"] for r in results] == ["REJECTED", "REJECTED"]
        assert all("History must be a list" in r["reason"] for r in results)
        assert all_stock() == before
    assert process_all("nope", {}) == []


def test_huge_price_is_excluded_instead_of_crashing_valuation():
    data.products["P001"]["price"] = 10 ** 400
    data.products["P002"]["cost"] = 1e308
    data.products["P003"]["price"] = float("1e308")
    assert set(reports.usable_products()) == {"P004"}
    value = reports.calculate_stock_value()["company"]
    assert all(math.isfinite(v) for v in value.values())
    capture(dashboard.print_reports, [], {})
    capture(dashboard.generate_inventory_dashboard, [], {})


def test_maximum_supported_amounts_never_produce_inf_or_nan():
    for product in data.products.values():
        product["price"] = validation.MAX_AMOUNT
        product["cost"] = validation.MAX_AMOUNT
    for branch in data.branches.values():
        for product_id in branch["inventory"]:
            branch["inventory"][product_id] = validation.MAX_STOCK
    value = reports.calculate_stock_value()
    for row in [value["company"], *value["branches"].values()]:
        assert all(math.isfinite(v) for v in row.values())
    capture(dashboard.generate_inventory_dashboard, [], {})


def test_is_amount_bounds():
    assert validation.is_amount(0) and validation.is_amount(validation.MAX_AMOUNT) and validation.is_amount(1.5)
    for bad in (-1, validation.MAX_AMOUNT + 1, 10 ** 400, float("nan"), float("inf"), True, "5", None):
        assert not validation.is_amount(bad), bad


def test_money_formatter_always_has_two_decimals():
    money = dashboard.make_money_formatter()
    assert money(1.5) == "$1.50" and money(100) == "$100.00" and money(0.1 + 0.2) == "$0.30"


def test_sample_output_file_matches_program_output():
    folder = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(folder, "sample_output.txt"), encoding="utf-8") as sample:
        expected = sample.read()
    assert capture(main_module.main) == expected


def test_workflow_file_runs_tests_on_push_and_pull_request():
    folder = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(folder, ".github", "workflows", "tests.yml"), encoding="utf-8") as workflow:
        text = workflow.read()
    assert "push" in text and "pull_request" in text and "python test_inventory_system.py" in text


def test_check_history_integrity_lists_ignored_entries():
    good = history_with(sale(id="S1", quantity=2))
    assert reports.check_history_integrity(good) == []
    bad = good + [
        {"id": "N1", "type": "customer_return", "branch": "B001", "product": "P001", "quantity": -100, "status": "SUCCESS"},
        {"id": "N2", "type": "sale", "branch": "B999", "product": "P001", "quantity": 5, "status": "SUCCESS"},
        {"id": "N3", "type": "sale", "branch": "B001", "product": "P001", "quantity": 5, "status": "REJECTED"},
        "junk",
    ]
    problems = reports.check_history_integrity(bad)
    assert len(problems) == 3 and "N1" in problems[0] and "N2" in problems[1] and "not a dictionary" in problems[2]
    assert reports.check_history_integrity({}) == ["History must be a list, got dict"]


def test_print_reports_warns_about_ignored_history_entries():
    history = history_with(sale(id="S1", quantity=2))
    history.append({"id": "N1", "type": "sale", "branch": "B999", "product": "P001", "quantity": 5, "status": "SUCCESS"})
    text = capture(dashboard.print_reports, history, {})
    assert "Data Warnings" in text and "N1" in text and "ignored" in text


def test_every_function_in_every_module_has_a_test():
    import ast
    with open(__file__, encoding="utf-8") as test_file:
        tree = ast.parse(test_file.read())
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                called.add(node.func.attr)
            elif isinstance(node.func, ast.Name):
                called.add(node.func.id)
        elif isinstance(node, ast.Attribute):
            called.add(node.attr)
    missing = []
    for module in (validation, txmod, reports, dashboard, main_module):
        for name, fn in inspect.getmembers(module, inspect.isfunction):
            if fn.__module__ == module.__name__ and name not in called:
                missing.append(f"{module.__name__}.{name}")
    assert not missing, missing


def run_all():
    tests = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith("test_") and callable(fn)]
    failures = 0
    for name, fn in tests:
        reset_data()
        try:
            fn()
        except Exception as error:
            failures += 1
            print(f"FAIL {name}: {type(error).__name__}: {error}")
    reset_data()
    print(f"{len(tests) - failures} passed, {failures} failed, {len(tests)} total")
    return failures


if __name__ == "__main__":
    raise SystemExit(run_all())
