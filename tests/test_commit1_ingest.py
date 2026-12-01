from decimal import Decimal
from pathlib import Path

from northwind.ingest.loader import compute_india_monthly_pl_summary, load_data_bundle


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_load_bundle_and_exact_line_numbers() -> None:
    bundle = load_data_bundle(DATA_DIR)

    assert set(bundle.entities.keys()) == {"US", "UK", "IN"}
    assert len(bundle.group_coa) == 31

    us_net = sum((row.signed_amount for row in bundle.trial_balances["US"]), Decimal("0.00"))
    assert us_net == Decimal("0.00")

    uk_rows = bundle.trial_balances["UK"]
    assert sum((row.signed_amount for row in uk_rows), Decimal("0.00")) == Decimal("0.00")
    wages_rows = [r for r in uk_rows if r.local_code == "7000"]
    assert len(wages_rows) == 2
    assert [(r.cost_centre, r.lineage.line_number, r.signed_amount) for r in wages_rows] == [
        ("CC-OPS", 18, Decimal("812500.00")),
        ("CC-SALES", 19, Decimal("812500.00")),
    ]

    sgd_row = next(r for r in uk_rows if r.local_code == "1210")
    assert sgd_row.lineage.line_number == 3
    assert sgd_row.txn_currency == "SGD"
    assert sgd_row.txn_amount == Decimal("40000.00")
    assert sgd_row.signed_amount == Decimal("23010.00")

    in_net = sum((row.signed_amount for row in bundle.trial_balances["IN"]), Decimal("0.00"))
    assert in_net == Decimal("0.00")

    for je in bundle.manual_journals:
        if je.entity_id in bundle.entities:
            assert je.currency == bundle.entities[je.entity_id].functional_currency


def test_india_monthly_pl_dynamic_split() -> None:
    bundle = load_data_bundle(DATA_DIR)
    summary = compute_india_monthly_pl_summary(bundle.india_monthly_pl)

    assert summary["q1_pre_acq_profit_inr"] == Decimal("18000000.00")
    assert summary["h2_pre_je_profit_inr"] == Decimal("42000000.00")
    assert summary["ytd_9m_profit_inr"] == Decimal("60000000.00")
    assert summary["h2_by_ledger_signed"]["IN-REV"] == Decimal("-437000000.00")
