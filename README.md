# Multi-Branch Inventory & Stock Management System

Python intern assignment. Console program, plain functions on dicts/lists/sets/tuples. No classes/OOP, no database
or file storage, no external packages, no frameworks (standard library only).

Supported Python: 3.10 or newer (developed and tested on 3.12 and 3.13).

## Files

| File | Purpose |
|---|---|
| `data.py` | Starter data: products, branches, transactions, batches, physical_stock (+ demo transactions) |
| `validation.py` | `validate_transaction()`, every individual check, safety limits and text-sanitising helpers |
| `transactions.py` | `process_transaction()`, `process_all()`, `process_sale/purchase/customer_return/supplier_return()`, `transfer_stock()` |
| `reports.py` | `generate_expiry_report()`, `generate_reorder_report()`, `calculate_stock_value()`, `generate_sales_report()`, `reconcile_inventory()` |
| `dashboard.py` | `print_reports()` and `generate_inventory_dashboard()` (the final dashboard) |
| `main.py` | Entry point: runs the starter + demo transactions and prints all reports and the dashboard |
| `test_inventory_system.py` | 170 tests: one or more per function, every mandatory edge case, regression, security and stress tests |
| `sample_output.txt` | Output of `python main.py` |
| `.github/workflows/tests.yml` | Runs the tests and the sample-output comparison on every push and pull request |

## How to run

```
python main.py
```

## How to test

No installation needed:

```
python test_inventory_system.py
```

`pytest test_inventory_system.py` also works if pytest happens to be installed (`setup_function` resets the data before each test).
A guard test fails if a function is added without a test that calls it, and another fails if any source file contains a comment or docstring.

## Transaction-processing logic

Every transaction goes through `process_transaction(txn, history)`:

1. `validate_transaction()` runs fixed checks in order: required fields -> field types -> duplicate id -> transaction type ->
   quantity -> branches -> product -> type-specific rules (stock sufficiency, same-branch transfer, customer-return limit,
   stock ceiling for incoming units).
2. If any check fails the result is `REJECTED` with a reason that names the problem (insufficient stock messages include
   *available* and *requested*; return messages include *sold / already returned / remaining / requested*). Stock is never touched.
3. If all checks pass, the matching `process_X()` handler changes stock and the result is `SUCCESS`.
4. `process_all()` appends each result to `history`. Later transactions use it for duplicate-id checks and customer-return limits.

## Inventory-consistency logic

- Stock only changes in `_adjust_stock()`, and only after validation. It re-checks everything (corrupt value, negative result,
  above ceiling), so even a bug elsewhere cannot create invalid stock.
- Transfers are all-or-nothing: a snapshot of every touched branch is restored if any step fails (`Rolled back, stock unchanged`).
- Customer returns are checked against real history: remaining returnable = SUCCESS sales - SUCCESS returns for that branch + product.
  Rejected transactions never count, and so do history entries with a non-positive, non-integer or oversized quantity or an unknown branch or product.
- Validation is read-only. A branch whose inventory exists but is not a dictionary is rejected and left untouched; a branch with no inventory key is treated as empty and created only when a transaction succeeds.
- `process_all()` with a history that is not a list returns a REJECTED result for every transaction and changes nothing.
- Reports never change state. Records with bad data are skipped and listed as warnings instead of crashing or distorting totals.

## Security / robustness hardening

| Risk | Protection |
|---|---|
| Negative, zero, float, bool, string, NaN quantities | Whole numbers only, must be > 0 |
| Absurd quantities (e.g. 10**30) | Max 1,000,000 per transaction, max 10,000,000 units per product per branch |
| Negative / NaN / infinite prices, costs, reorder levels, or missing name/category in product data | Such products are excluded from reports and flagged in "Data Warnings" |
| Corrupt stock values (negative, text, float) | Transactions on them are rejected; reports ignore them |
| Duplicate-id bypass (`"t001"`, `" T001"`) | Ids compared trimmed and case-insensitively |
| Log / terminal injection (newlines, ANSI escapes in ids, names) | All untrusted text is escaped, quoted and length-limited before being printed |
| Forged or damaged history entries | Listed under "Data Warnings"; reports and return checks ignore entries with invalid status, quantity (must be a whole number from 1 to 1,000,000), branch or product |
| Monetary overflow | Prices, costs and reorder levels must be finite and at most 1,000,000,000,000; other products are excluded and flagged |
| Corrupt stock in reconciliation | The row is skipped and listed as an issue; it never counts as MATCHED |
| Batch ids and expiry days | Batch ids must be printable text up to 64 characters; expiry days must be whole numbers within +/-100,000 |
| Crash on malformed input (`None`, strings, lists, missing keys) | Every problem becomes a `REJECTED` result with a reason |
| Input mutation / result forgery | Results are copies; `status` and `reason` are set last and cannot be overridden by input |

Not in scope for this console assignment: concurrency/locking (single-threaded), persistence and authentication.

## Notes

- `generate_sales_report()` counts only `SUCCESS` sales and subtracts customer returns, so revenue, cost and units are net figures.
  "Top Product" on the dashboard is the highest-revenue product.
- Expiry classification: <= 0 Expired, 1-7 Critical, 8-30 Expiring Soon, > 30 Safe. Duplicate batch ids, unknown products/branches,
  non-integer or non-positive quantities and non-integer expiry days are skipped and listed.
- Python concepts used where they fit the problem: dicts/lists everywhere, sets (valid types, id lookup, distinct low-stock products),
  tuples (field lists, constants), comprehensions, `lambda` (`_top` key), `*args` (`run_checks`), `**kwargs` (`total_quantity`,
  `build_result`), LEGB (`make_money_formatter` closure, module-level `WIDTH`, local variables).
- Money is always printed with two decimals, for example `$1.50`.
