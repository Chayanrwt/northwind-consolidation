from decimal import Decimal
from pathlib import Path

from northwind.audit.issue_tracker import IssueTracker
from northwind.engine.acquisition import process_india_acquisition_and_carveout
from northwind.engine.fx import FxEngine
from northwind.engine.intercompany import reconcile_and_eliminate_intercompany
from northwind.engine.journals import evaluate_manual_journals
from northwind.ingest.loader import load_data_bundle
from northwind.validation.coa_validator import resolve_entity_coa_mappings

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_fx_triangulation_and_missing_sgd_closing_rate() -> None:
    bundle = load_data_bundle(DATA_DIR)
    issues = IssueTracker()
    fx = FxEngine(bundle.fx_rates, issues)

    closing_inr = fx.get_rate("GBP", "INR", "closing")
    assert closing_inr.is_triangulated is True
    assert closing_inr.rate == Decimal("1.2530") * Decimal("85.62")

    h2_avg_inr = fx.get_rate("GBP", "INR", "h2_average")
    assert h2_avg_inr.is_triangulated is True
    assert h2_avg_inr.rate == Decimal("1.2840") * Decimal("83.95")

    spot_inr = fx.get_rate("GBP", "INR", "spot")
    assert spot_inr.is_triangulated is True
    assert spot_inr.rate == Decimal("1.2645") * Decimal("83.39")

    sgd_res = fx.remeasure_foreign_monetary_items(bundle.trial_balances["UK"])
    assert sgd_res["sgd_bank_gbp"] is None
    assert "40,000.00 SGD" in str(sgd_res["sgd_null_reason"])
    missing_fx_issues = [i for i in issues.records if i.category == "MISSING_FX_RATE"]
    assert len(missing_fx_issues) == 1
    assert missing_fx_issues[0].disposition == "blocked"
    assert missing_fx_issues[0].line_number == 3


def test_india_h2_carveout_goodwill_and_nci() -> None:
    bundle = load_data_bundle(DATA_DIR)
    issues = IssueTracker()
    fx = FxEngine(bundle.fx_rates, issues)

    resolved_mappings = {
        ent_id: resolve_entity_coa_mappings(
            entity_id=ent_id,
            tb_lines=bundle.trial_balances[ent_id],
            mapping_rules=bundle.mappings.get(ent_id, []),
            group_coa=bundle.group_coa,
            issues=issues,
        )
        for ent_id in ("US", "UK", "IN")
    }
    je_res = evaluate_manual_journals(
        journals=bundle.manual_journals,
        entities=bundle.entities,
        group_coa=bundle.group_coa,
        resolved_mappings=resolved_mappings,
        issues=issues,
    )
    posted_in = [je for je in je_res.posted_entries if je.entity_id == "IN"]
    us_inv_in = next(r for r in bundle.trial_balances["US"] if r.local_code == "1610")

    acq_res = process_india_acquisition_and_carveout(
        india_entity=bundle.entities["IN"],
        in_tb_lines=bundle.trial_balances["IN"],
        in_monthly_pl=bundle.india_monthly_pl,
        in_mapping=resolved_mappings["IN"],
        group_coa=bundle.group_coa,
        posted_in_journals=posted_in,
        us_investment_in_india_usd=us_inv_in.signed_amount,
        us_investment_lineage=[us_inv_in.lineage],
        fx=fx,
        issues=issues,
    )

    assert acq_res.h2_pre_je_profit_inr == Decimal("42000000.00")
    assert acq_res.goodwill_inr == Decimal("147600000.00")
    assert acq_res.goodwill_closing_gbp.quantize(Decimal("0.01")) == Decimal("1375815.07")
    assert acq_res.investment_in_india_us_gbp.quantize(Decimal("0.01")) == Decimal("6603650.00")
    assert acq_res.profit_nci_gbp == (
        Decimal("0.20") * acq_res.h2_post_je_profit_inr
    ) / (Decimal("1.2840") * Decimal("83.95"))


def test_intercompany_in_transit_and_fx_differences() -> None:
    bundle = load_data_bundle(DATA_DIR)
    issues = IssueTracker()
    fx = FxEngine(bundle.fx_rates, issues)

    ic_res = reconcile_and_eliminate_intercompany(
        ic_records=bundle.intercompany,
        us_tb_lines=bundle.trial_balances["US"],
        uk_tb_lines=bundle.trial_balances["UK"],
        group_coa=bundle.group_coa,
        fx=fx,
        issues=issues,
    )

    assert ic_res.uk_in_transit_expense_6300_gbp.quantize(Decimal("0.01")) == Decimal("8108.54")
    assert ic_res.uk_ic_payable_fx_loss_7300_gbp.quantize(Decimal("0.01")) == Decimal("11957.88")
    assert ic_res.eliminated_ic_receivable_1250_gbp.quantize(Decimal("0.01")) == Decimal("510774.14")
    assert ic_res.eliminated_ic_payable_2150_gbp.quantize(Decimal("0.01")) == Decimal("510774.14")
    assert ic_res.eliminated_ic_income_4200_gbp.quantize(Decimal("0.01")) == Decimal("500782.47")
    assert ic_res.eliminated_ic_expense_6300_gbp.quantize(Decimal("0.01")) == Decimal("498816.26")
    assert ic_res.ic_pl_fx_difference_7300_gbp.quantize(Decimal("0.01")) == Decimal("1966.21")
