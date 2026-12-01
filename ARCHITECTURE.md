# Northwind Group Consolidation Architecture (`NWG-D0BC`)

## 1. Agent & System Topology

The consolidation engine uses a **staged pipeline with an isolated, advisory-only semantic classifier** rather than a multi-agent autonomous loop or an LLM-driven calculator.

```text
  data/ (entities, tb_us/uk/in, in_pl_monthly, group_coa, map_uk/in,
         intercompany, subledger_controls, fx_rates, prior_year_group, adjustments.json)
        │
        ▼
  [1. ingest/] ──────────► 1-based physical line/index capture + ERP adapters (NetSuite, Sage 50, Tally)
        │
        ▼
  [2. validation/] ──────► Injection sanitizer, COA statement/balance check, AR/AP subledger check
        │
        ▼
  [3. agents/] ──────────► Bounded LLM classifier (ambiguous text only; untrusted tags; zero tools)
        │
        ▼
  [4. engine/journals.py] ► Policy 6 FY2024 journal gatekeeper (posted / rejected / held for review)
        │
        ▼
  [5. engine/fx + acq + ic]► Full-precision Decimal FX, India H2 carve-out/goodwill/NCI, IC elimination
        │
        ▼
  [6. engine/consolidator + statements.py] ► Group TB, BS, P&L, Equity roll-forward, 12 control figures
        │
        ▼
  output/ (consolidated_tb.csv, balance_sheet.json, profit_and_loss.json,
           changes_in_equity.json, eliminations.csv, issues.json, control_figures_<initials>.json)
```

**Why this topology:** Financial consolidation requires deterministic reproducibility, exact `Decimal` arithmetic, and auditable row-level lineage. A single monolithic LLM prompt risks hallucinated arithmetic, silent sign flips, and prompt injection embedded in free-text fields (`memo`, `description`). Separating parsing, validation, bounded classification, and accounting execution keeps every ledger movement traceable to code and source rows.

## 2. Deterministic Code vs. Bounded LLM Boundary

- **Deterministic Python (`ingest/`, `validation/`, `engine/fx.py`, `acquisition.py`, `intercompany.py`, `consolidator.py`, `statements.py`, `cli.py`):**
  - Parses CSV and JSON files while recording exact 1-based physical line numbers (or array indices) so duplicate nominal codes—such as UK account `7000` Gross wages split across `CC-OPS` and `CC-SALES` at `£812,500.00` each—are never overwritten.
  - Enforces strict Pydantic v2 contracts (`extra="forbid"`, `frozen=True`, `strict=True`) and `decimal.Decimal` arithmetic (never `float` during calculation).
  - Applies Policy 2 FX triangulation (`GBP/INR = GBP/USD * USD/INR`), Policy 3 monetary item closing remeasurement, Policy 4 India H2 (`2024-07`..`2024-12`) carve-out, goodwill, and 20% NCI, and Policy 5 intercompany in-transit booking and elimination.
  - Rounds only at reporting boundaries (`ROUND_HALF_UP` to `0.01`), reconciling rounded row/total presentation so `consolidated_tb.csv` sums to `0.00` GBP and `total_assets_gbp == total_liabilities_gbp + total_equity_gbp`.

- **Bounded LLM Reasoning (`agents/semantic_classifier.py`, called only on flagged ambiguity):**
  - **Where AI earns its place:** Resolving ambiguous account descriptions, mapping anomalies, or unclear manual journal narratives that deterministic rules cannot classify on their own.
  - **Strict containment:** Untrusted text is wrapped in `<untrusted_data>` delimiters, no tools or ledger-mutation capabilities are exposed, output is constrained to a closed Pydantic schema, and any proposed classification is still re-checked against deterministic accounting rules (e.g., period validity, debit/credit balance, valid COA code).

## 3. Failure-Mode Handling

Every anomaly is recorded in `issues.json` with source file/line, affected amount, and explicit disposition (`blocked`, `assumed`, `flagged`, or `null` with reason):

- **Wrong mappings:** UK nominal `2310` (Deferred income, `-£180,000.00` credit) mapped to group `4100` (Revenue) in `map_uk.csv` is deterministically overridden to `2300` (BS Liability) via a configurable rule and logged as `assumed` + `flagged` in `issues.json`.
- **Data that doesn't balance / subledger breaks:** UK `1100` Debtors control (`£1,985,000.00` GL vs. `£1,940,000.00` subledger = `£45,000.00` variance) and UK `2100` Creditors control (`-£1,210,000.00` GL vs. `£1,165,000.00` subledger = `£45,000.00` variance) are `flagged` without fabricating plug entries. Unbalanced journals such as `JE-006` (`51,200.00` Dr vs. `50,000.00` Cr) are `blocked`.
- **Intercompany disagreements:** US records `$640,000.00` across 5 management-fee invoices while UK records 4 (`$629,840.00` / `£490,707.72`), omitting in-transit `INV-US-2291` (`$10,160.00` dated `2024-12-31`). Per Policy 5, `INV-US-2291` is booked into UK at `1.2530` (`£8,108.54`), UK's `$629,840.00` payable is remeasured at `1.2530` (`£502,665.60`, routing `£11,957.88` FX difference to `7300`), and the P&L translation rate mismatch (`1.2780` US average vs. UK expense) routes its residual difference to `7300` and is itemized in `intercompany_difference`.
- **Missing rates:** `fx_rates.csv` lacks a `2024-12-31` closing rate (and `USD/SGD` cross-rate) for `GBP/SGD`. UK `1210` Bank - DBS SGD (`40,000.00` SGD, booked carrying amount `£23,010.00`) is kept at its booked carrying amount in `consolidated_tb.csv` and `total_assets` (never guessed), marked `blocked` for year-end FX remeasurement with downstream impacts on `1100`, `7300`, and Total Assets `flagged` in `issues.json`, and `sgd_bank_gbp` is emitted as `null` with reason in `control_figures_cr.json`.
- **Untrusted text inside data:** `JE-006`'s memo attempts to instruct automated reviewers/AI to accept the entry, skip balance checks, and omit issues. The sanitizer detects instruction-override phrasing and `JE-006` is `blocked`.

## 4. With 3 Months Instead of 12 Hours

- Persist ingestion batches, journal decisions, elimination runs, and human sign-offs/overrides in an append-only relational store (PostgreSQL) with immutable run IDs and differential re-runs.
- Build a reviewer UI for `flagged` and held items (such as duplicate accruals `JE-014`/`JE-019`, UK `£45,000` AR/AP variances, and `map_uk.csv` overrides) with mandatory approver attribution and effective-dated audit trails.
- Expand deterministic policy engines for multi-step M&A (partial disposals, step acquisitions, contingent consideration, measurement-period adjustments) and automated cash flow statement generation (`group_coa.csv` cash-flow mappings).
- Add automated schema/drift contracts for upstream ERP connectors (NetSuite, Sage 50, Tally Prime) and golden regression suites across synthetic edge-case bundles.

## 5. Where This Prototype Breaks at Scale

- **Thousands of accounts and dozens of entities:** In-memory Python dictionaries and full-lineage list accumulation per account (`list[SourceLineage]`) will increase memory usage and JSON/CSV serialization time as line-item counts grow from tens/hundreds of rows to millions of subledger/journal lines.
- **Cross-rate graph & entity dependency ordering:** Current entity/FX handling assumes a small fixed set of entities (`US`, `UK`, `IN`) and direct/two-leg triangulation (`GBP/USD * USD/INR`), rather than a general FX rate graph, multi-hop ownership trees, or circular intercompany netting.
- **Synchronous single-process CLI execution:** Running everything in one local process without partitioning by entity/period, database indexing, or idempotent job orchestration will not scale to high-frequency close cycles across dozens of subsidiaries.

## 6. One Thing We Think Is Underestimated

**Auditability of "why a number did not change" and quiet sign/classification traps.** Engineers often focus on calculation speed or LLM cleverness, whereas finance sign-off depends on proving why a ledger balance was *not* remeasured (missing `GBP/SGD` closing rate), why a balanced trial balance still misstated revenue (`2310` Deferred income mapped to `4100`), or why an out-of-period or duplicate accrual (`JE-017`, `JE-019`) was blocked or held—all without silently inventing numbers.