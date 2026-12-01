# Key Engineering and Accounting Decisions (`NWG-D0BC`)

## 1. Line-Indexed Ingestion Over Nominal-Code Keying
- **Options:** Key trial balance rows by `(entity_id, local_account_code)` vs. index every raw row by `(entity_id, file_name, 1-based line_number)` and aggregate by `(entity_id, group_code)` after normalization.
- **Trade-offs:** Keying by local nominal code is simpler in memory, but silently overwrites split rows sharing a nominal code. Indexing by physical line number preserves exact `file:line` lineage and prevents data loss.
- **Decision & AI pushback:** Indexed every raw row by physical line number. In `tb_uk.csv`, nominal code `7000` appears on two cost-centre rows (`£812,500.00` each); line-indexed ingestion retains both rows and their distinct line numbers.

## 2. Deterministic-First Pipeline with Bounded Semantic Classification
- **Options:** Let an LLM agent orchestrate tool calls and compute/adjust balances vs. keep all arithmetic and policy rules in deterministic Python and invoke an isolated LLM classifier only on ambiguous text.
- **Trade-offs:** Autonomous agents handle open-ended text flexibly but introduce non-determinism, arithmetic errors, and prompt-injection exposure. Deterministic code is rigid on novel phrasing unless paired with a bounded classifier.
- **Decision & AI pushback:** Enforced a strict boundary: `Decimal` math, schema validation, FX, carve-outs, and eliminations live in deterministic Python; the LLM classifier receives `<untrusted_data>` with zero tools and returns a constrained schema that deterministic rules still verify.

## 3. Missing `GBP/SGD` Closing Rate: Retain Booked Carrying Amount & Emit `null` Control Figure
- **Options:** Estimate/extrapolate a closing `GBP/SGD` rate or zero out UK `1210` Bank - DBS SGD (`40,000.00` SGD, booked carrying amount `£23,010.00`) vs. keep the booked carrying amount in `consolidated_tb.csv` and `total_assets`, flag downstream impacts in `issues.json`, and emit `sgd_bank_gbp: null` with reason in `control_figures_cr.json`.
- **Trade-offs:** Guessing a rate violates the assignment rule against inventing missing inputs; dropping the balance breaks ledger continuity or understates cash.
- **Decision & AI pushback:** Kept the booked `£23,010.00` carrying amount in `consolidated_tb.csv` and `total_assets`, logged `1210` remeasurement as `blocked` with downstream impacts on `1100`, `7300`, and Total Assets `flagged` in `issues.json`, and set `sgd_bank_gbp` to `null` with an explicit reason in `control_figures_cr.json`.

## 4. Configurable Override for UK `2310` Deferred Income Mis-Mapping
- **Options:** Leave `map_uk.csv` line 12 (`2310` Deferred income -> `4100` Revenue) untouched, fail the entire run, or apply a configurable deterministic override to `2300` (BS Liability) and record it as `assumed` + `flagged`.
- **Trade-offs:** Leaving it unadjusted overstates revenue and profit by `£180,000.00` despite a balanced TB; hard-failing blocks the rest of the consolidation run.
- **Decision & AI pushback:** Implemented a deterministic COA statement/name validation rule (made configurable rather than buried as an ad-hoc hack) that maps `2310` to `2300` and records `assumed` + `flagged` in `issues.json` for finance review.

## 5. Dynamic India H2 Pre-JE Profit & Q1 Retained-Earnings Bridge (`3200`)
- **Options:** Hardcode India H2 net profit or compute H2 dynamically from `in_pl_monthly.csv` (`2024-07`..`2024-12`) and bridge carved-out Q1 pre-acquisition profit (`18,000,000` INR) into `3200` Retained earnings before elimination.
- **Trade-offs:** Hardcoding risks stale/wrong numbers; omitting the `18,000,000` INR Q1 bridge leaves a debit against `3200` unoffset upon elimination (`ELIM-IN-ACQ-02`), throwing off the consolidated TB.
- **Decision & AI pushback:** Pushed back when the initial design stated `34,000,000` INR for India H2 pre-JE net profit instead of `42,000,000` INR (`60,000,000` INR 9M YTD minus `18,000,000` INR Q1 Apr–Jun from `in_pl_monthly.csv`), and added the `18,000,000` INR Q1 retained-earnings bridge (`-18,000,000 / 107.28186 = -£167,782.33`) to `3200` in `acquisition.py` so `3200` nets to zero after elimination.

## 6. Explicit Policy 6 Journal Gatekeeper Rules (`JE-006`, `JE-016`, `JE-017`, `JE-014`/`JE-019`)
- **Options:** Auto-post all manual journals in `adjustments.json` or apply deterministic validity/injection/period/account checks with explicit handling for traps and duplicates.
- **Trade-offs:** Blindly posting lets prompt injections, unbalanced entries, out-of-period items, and duplicate accruals corrupt FY2024 statements.
- **Decision & AI pushback:** Enforced explicit rules blocking `JE-006` (both the `£1,200` imbalance and prompt-injection memo), blocking `JE-016` (invalid account `IN-GST-ITC`), blocking `JE-017` (out-of-period date `2025-01-06`), and posting one `£48,000` external audit fee accrual while holding the duplicate (`JE-014`/`JE-019`) for review.