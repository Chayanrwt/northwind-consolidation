import csv
import json
from decimal import Decimal
from pathlib import Path

from northwind.cli import run_pipeline
from northwind.engine.statements import build_financial_statements

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"


def test_end_to_end_consolidation_invariants_and_outputs(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    result = run_pipeline(DATA_DIR, out_dir, initials="cr")

    tb_net = sum((r.consolidated_gbp for r in result.tb_rows), Decimal("0.00"))
    assert tb_net == Decimal("0.00")

    assert result.total_assets_gbp == (result.total_liabilities_gbp + result.total_equity_gbp)
    assert result.group_profit_gbp == (result.profit_owners_gbp + result.profit_nci_gbp)

    by_code = {r.group_account_code: r for r in result.tb_rows}
    for ic_code in ("1250", "2150", "4200", "6300"):
        assert by_code[ic_code].consolidated_gbp == Decimal("0.00")

    assert by_code["2300"].uk_gbp == Decimal("-180000.00")

    stmts = build_financial_statements(result)
    assert stmts["balance_sheet"].validation_passed is True
    assert stmts["profit_and_loss"].validation_passed is True
    assert stmts["changes_in_equity"].validation_passed is True

    expected_files = {
        "consolidated_tb.csv",
        "eliminations.csv",
        "balance_sheet.json",
        "profit_and_loss.json",
        "changes_in_equity.json",
        "issues.json",
        "control_figures_cr.json",
    }
    assert {p.name for p in out_dir.iterdir()} == expected_files

    with (out_dir / "consolidated_tb.csv").open("r", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
        assert len(rows) == 31
        assert all(row["source_rows"].strip() for row in rows)

    ctrl = json.loads((out_dir / "control_figures_cr.json").read_text(encoding="utf-8"))
    assert len(ctrl) == 12
    assert ctrl["sgd_bank_gbp"]["value"] is None
    assert "40,000.00 SGD" in ctrl["sgd_bank_gbp"]["null_reason"]
    assert ctrl["goodwill_closing"]["value"] == 1375815.07


def test_changes_in_equity_roll_forward_ties_to_zero(tmp_path: Path) -> None:
    out_dir = tmp_path / "output"
    result = run_pipeline(DATA_DIR, out_dir, initials="cr")
    stmts = build_financial_statements(result)
    cie = stmts["changes_in_equity"]

    assert cie.validation_passed is True

    open_items = cie.sections["opening_balances"]
    mov_items = cie.sections["movements"]
    close_items = cie.sections["closing_balances"]

    assert [i.line_code for i in close_items] == [
        "EQ-CLOSE-SC",
        "EQ-CLOSE-RE",
        "EQ-CLOSE-CTA",
        "EQ-CLOSE-NCI",
    ]

    open_sum = sum((i.amount_gbp or Decimal("0.00") for i in open_items), Decimal("0.00"))
    mov_sum = sum((i.amount_gbp or Decimal("0.00") for i in mov_items), Decimal("0.00"))
    close_sum = sum((i.amount_gbp or Decimal("0.00") for i in close_items), Decimal("0.00"))

    assert (open_sum + mov_sum).quantize(Decimal("0.01")) == close_sum.quantize(Decimal("0.01"))
    assert close_sum.quantize(Decimal("0.01")) == cie.totals["closing_total_equity"].amount_gbp
    assert close_sum.quantize(Decimal("0.01")) == result.total_equity_gbp
