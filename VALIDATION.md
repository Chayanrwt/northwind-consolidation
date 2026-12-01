# Validation, Manual Recomputation, and AI Error Log (`NWG-D0BC`)

## 1. Automated Invariant & Guardrail Checks

The test suite (`tests/test_commit1_ingest.py` through `tests/test_commit4_invariants.py`) verifies:
- **Lineage completeness:** Every row in `consolidated_tb.csv` and `eliminations.csv` carries non-empty source file and line/index references (`source_rows` / `eliminated_source_rows`).
- **Consolidated TB zero-sum:** Sum of `consolidated_gbp` across all 31 group COA rows equals `0.00` GBP (`Debits == Credits`).
- **Balance Sheet & Equity identities:** `total_assets_gbp == total_liabilities_gbp + total_equity_gbp`, `group_profit_gbp == profit_owners_gbp + profit_nci_gbp`, and `build_financial_statements` passes structural checks across `balance_sheet`, `profit_and_loss`, and `changes_in_equity`.
- **Intercompany elimination:** Group IC accounts `1250`, `2150`, `4200`, and `6300` eliminate to `0.00` GBP on consolidation.
- **Mapping & missing-rate guardrails:** UK `2310` (`-£180,000.00` credit) lands in `2300` rather than `4100`; `sgd_bank_gbp` is `null` with its `40,000.00 SGD` reason; prompt injection and invalid/out-of-period journals are blocked.

## 2. Independent Manual Recomputation Checks

Key figures were cross-checked by hand in `Decimal` from raw inputs:
- **India H2 pre-JE profit:** From `in_pl_monthly.csv`, 9-month YTD profit (`2024-04`..`2024-12`) is `60,000,000.00` INR and Q1 (`2024-04`..`2024-06`) profit is `18,000,000.00` INR, giving H2 (`2024-07`..`2024-12`) pre-JE profit of `42,000,000.00` INR (`60,000,000.00 - 18,000,000.00`).
- **India completion net assets & Q1 equity bridge:** Q1 profit (`18,000,000.00` INR) is folded into completion net assets (`678,000,000.00` INR) and bridged into `3200` (`-18,000,000.00 / 107.28186 = -£167,782.33` at full precision) prior to elimination.
- **UK intercompany in-transit & remeasurement:** Missing `2024-12-31` invoice `INV-US-2291` (`$10,160.00` USD) translates at `GBP/USD` closing `1.2530` to `£8,108.54`. UK's `$629,840.00` USD payable (`2150`, carried at `-£490,707.72`) remeasures at `1.2530` to `£502,665.60` (`£11,957.88` FX difference to `7300`), bringing total UK `2150` payable to `$640,000.00 / 1.2530 = £510,774.14` to match US `1250` receivable (`£510,774.14`).
- **US investment in UK (`1600` vs. UK `3100`):** `$1,270,000.00` USD / `1.2530 = £1,013,567.44` vs. UK share capital `£1,000,000.00`, yielding a `£13,567.44` translation difference to `3300`.
- **Control figure `goodwill_closing`:** `1375815.07` GBP (`1,375,815.07` GBP), verified against `control_figures_cr.json`.

## 3. AI Bugs Caught & Fixing Commit Hashes

| # | Bug / Error Caught | Where It Occurred | Fixing Commit Hash |
| --- | --- | --- | --- |
| 1 | Wrong test assertion on US investment in GBP (`Decimal('6603650.00')` instead of `Decimal('6603649.98')`, as `8,274,373.43 / 1.2530 = 6603649.984...`) and missing `18,000,000` INR Q1 retained-earnings bridge into `3200` before elimination | `tests/test_commit3_fx_acq_ic.py`, `src/northwind/engine/acquisition.py` | `53ed6fa` |
| 2 | 2-decimal-place (`ROUND_HALF_UP`) rounding drift across individual TB/statement rows causing `0.01` GBP rounding discrepancies between row sums, `consolidated_tb.csv` zero-sum check, and `total_assets_gbp == total_liabilities_gbp + total_equity_gbp` | `src/northwind/engine/consolidator.py`, `src/northwind/engine/statements.py` | `454f0a7` |
| 3 | `changes_in_equity.json` reused `equity_items` (`BS-*`) for `closing_balances` instead of dedicated `EQ-CLOSE-*` lines, left a `£1,641,510.00` roll-forward gap against `closing_total_equity`, and hardcoded `validation_passed=True` instead of checking the roll-forward tie-out | `src/northwind/engine/statements.py`, `tests/test_commit4_invariants.py` | `dccebe5` |
