# Northwind Group Consolidation Engine (Bundle ID: `NWG-D0BC`)

Deterministic-first financial consolidation pipeline in Python for Northwind Group (FY2024, presented in GBP), combining strict schema validation, full-precision `Decimal` accounting rules, source-row lineage tracking, and bounded semantic classification.

## Prerequisites & Setup

- Python `>=3.11`
- Install package and test dependencies:

```bash
pip install -e ".[dev]"
```

## Single-Command Execution

Run the consolidation pipeline to generate all required artifacts in `output/`:

```bash
python -m northwind.cli --data-dir data --output-dir output --initials cr
```

(Or use the console script `northwind-consolidate` after editable install.)

### Generated Outputs (`output/`)

| Artifact | Purpose |
| --- | --- |
| `consolidated_tb.csv` | Consolidated trial balance in GBP (`us_gbp`, `uk_gbp`, `in_gbp`, `adjustments_gbp`, `eliminations_gbp`, `consolidated_gbp`) with semicolon-delimited `source_rows` lineage |
| `balance_sheet.json` | Consolidated Balance Sheet as at 31 December 2024 (including NCI and translation reserve) |
| `profit_and_loss.json` | Consolidated Profit & Loss Statement for FY2024 (including owner vs. NCI profit attribution) |
| `changes_in_equity.json` | Consolidated Statement of Changes in Equity for FY2024 |
| `eliminations.csv` | Intercompany and investment/equity elimination entries with eliminated source row references |
| `issues.json` | Every detected data defect, policy exception, or anomaly, categorized with disposition (`blocked`, `assumed`, `flagged`, or `null` with reason) |
| `control_figures_cr.json` | The 12 control figures (numeric values, structured breakdowns/counts, or `null` with explicit reason) |

## Running Tests & Linting

```bash
pytest
ruff check src tests
```

## AI Session Transcripts

Unedited session transcripts (with secrets/credentials redacted) are stored in `transcripts/`.