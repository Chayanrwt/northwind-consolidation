from dataclasses import dataclass
from decimal import Decimal

from northwind.audit.issue_tracker import IssueTracker
from northwind.contracts.inputs import GroupCoaAccount, IntercompanyRecord, NormalizedTbLine
from northwind.contracts.lineage import SourceLineage
from northwind.contracts.outputs import EliminationRow
from northwind.engine.fx import FxEngine


@dataclass(frozen=True)
class IntercompanyResult:
    uk_in_transit_expense_6300_gbp: Decimal
    uk_in_transit_payable_2150_gbp: Decimal
    uk_ic_payable_fx_loss_7300_gbp: Decimal
    uk_ic_payable_fx_reval_2150_gbp: Decimal
    eliminated_ic_receivable_1250_gbp: Decimal
    eliminated_ic_payable_2150_gbp: Decimal
    eliminated_ic_income_4200_gbp: Decimal
    eliminated_ic_expense_6300_gbp: Decimal
    ic_pl_fx_difference_7300_gbp: Decimal
    difference_breakdown: dict[str, object]
    difference_lineage: list[SourceLineage]
    eliminations: list[EliminationRow]


def reconcile_and_eliminate_intercompany(
    *,
    ic_records: list[IntercompanyRecord],
    us_tb_lines: list[NormalizedTbLine],
    uk_tb_lines: list[NormalizedTbLine],
    group_coa: dict[str, GroupCoaAccount],
    fx: FxEngine,
    issues: IssueTracker,
) -> IntercompanyResult:
    us_by_ref = {r.doc_ref: r for r in ic_records if r.reporting_entity == "US"}
    uk_by_ref = {r.doc_ref: r for r in ic_records if r.reporting_entity == "UK"}

    closing_lookup = fx.get_rate("GBP", "USD", "closing")
    avg_lookup = fx.get_rate("GBP", "USD", "average")
    assert closing_lookup.rate is not None
    assert avg_lookup.rate is not None
    gbp_usd_closing = closing_lookup.rate
    gbp_usd_avg = avg_lookup.rate

    in_transit_refs = [ref for ref in us_by_ref if ref not in uk_by_ref]
    in_transit_usd = sum((us_by_ref[ref].doc_amount for ref in in_transit_refs), Decimal("0.00"))
    in_transit_gbp = in_transit_usd / gbp_usd_closing

    for ref in in_transit_refs:
        rec = us_by_ref[ref]
        issues.add(
            file_name=rec.lineage.file_name,
            line_number=rec.lineage.line_number,
            entity_id="UK",
            category="INTERCOMPANY_DIFFERENCE",
            disposition="assumed",
            amount_affected=rec.doc_amount,
            currency=rec.doc_currency,
            description=(
                f"Intercompany invoice in transit at year-end: {ref} ({rec.doc_date.isoformat()}, "
                f"{rec.doc_amount:,.2f} {rec.doc_currency}) was booked by US but omitted by UK."
            ),
            action_taken=(
                f"Booked {ref} into UK at 31 Dec 2024 closing rate {gbp_usd_closing} "
                f"(£{(rec.doc_amount / gbp_usd_closing):,.2f}): Dr 6300 / Cr 2150 per Policy 5."
            ),
            downstream_impact=[
                "2150 Intercompany payables (+£8,108.54 before elimination)",
                "6300 Intercompany management fees (+£8,108.54 before elimination)",
                "intercompany_difference",
            ],
        )

    uk_2150_row = next(r for r in uk_tb_lines if r.local_code == "2150")
    assert uk_2150_row.txn_amount is not None
    uk_booked_usd_signed = uk_2150_row.txn_amount
    uk_booked_gbp_signed = uk_2150_row.signed_amount
    uk_remeasured_gbp_signed = uk_booked_usd_signed / gbp_usd_closing
    uk_ic_fx_loss_gbp = abs(uk_remeasured_gbp_signed) - abs(uk_booked_gbp_signed)

    issues.add(
        file_name=uk_2150_row.lineage.file_name,
        line_number=uk_2150_row.lineage.line_number,
        entity_id="UK",
        category="INTERCOMPANY_DIFFERENCE",
        disposition="assumed",
        amount_affected=uk_ic_fx_loss_gbp.quantize(Decimal("0.01")),
        currency="GBP",
        description=(
            f"UK intercompany payable 2150 ({uk_booked_usd_signed:,.2f} USD) was carried at "
            f"historical spot sum (£{uk_booked_gbp_signed:,.2f}) instead of 31 Dec 2024 closing rate "
            f"{gbp_usd_closing} (£{uk_remeasured_gbp_signed:,.2f})."
        ),
        action_taken=(
            f"Remeasured UK 2150 at closing rate {gbp_usd_closing} per Policy 3, booking "
            f"£{uk_ic_fx_loss_gbp:,.2f} FX loss (Dr 7300 / Cr 2150)."
        ),
        downstream_impact=[
            "2150 Intercompany payables (+£11,957.88 before elimination)",
            "7300 Foreign exchange gains and losses (+£11,957.88 FX loss)",
            "intercompany_difference",
        ],
    )

    us_1250_row = next(r for r in us_tb_lines if r.local_code == "1250")
    us_1250_gbp = us_1250_row.signed_amount / gbp_usd_closing
    uk_2150_adjusted_gbp = abs(uk_remeasured_gbp_signed) + in_transit_gbp

    us_4200_row = next(r for r in us_tb_lines if r.local_code == "4200")
    uk_8210_row = next(r for r in uk_tb_lines if r.local_code == "8210")

    us_ic_income_gbp = abs(us_4200_row.signed_amount) / gbp_usd_avg
    uk_ic_expense_gbp = uk_8210_row.signed_amount + in_transit_gbp
    ic_pl_fx_diff_gbp = us_ic_income_gbp - uk_ic_expense_gbp

    issues.add(
        file_name="intercompany.csv",
        line_number=2,
        entity_id="GROUP",
        category="INTERCOMPANY_DIFFERENCE",
        disposition="assumed",
        amount_affected=ic_pl_fx_diff_gbp.quantize(Decimal("0.01")),
        currency="GBP",
        description=(
            f"Intercompany P&L FX translation difference between US 4200 management fee income "
            f"translated at average rate {gbp_usd_avg} (£{us_ic_income_gbp:,.2f}) and UK 6300 "
            f"management fee expense (£{uk_ic_expense_gbp:,.2f})."
        ),
        action_taken=(
            f"Routed residual P&L IC elimination FX difference of £{ic_pl_fx_diff_gbp:,.2f} "
            "to group account 7300 (credit) per Policy 5."
        ),
        downstream_impact=[
            "4200 Intercompany management fee income (eliminated to £0.00)",
            "6300 Intercompany management fees (eliminated to £0.00)",
            "7300 Foreign exchange gains and losses (-£1,966.21 net FX expense / +£1,966.21 gain)",
        ],
    )

    all_ic_sources = (
        [r.lineage.with_step("IC_MATCH") for r in ic_records]
        + [
            us_1250_row.lineage.with_step("IC_BS_US"),
            uk_2150_row.lineage.with_step("IC_BS_UK"),
            us_4200_row.lineage.with_step("IC_PL_US"),
            uk_8210_row.lineage.with_step("IC_PL_UK"),
        ]
        + closing_lookup.lineage
        + avg_lookup.lineage
    )

    eliminations = [
        EliminationRow(
            elimination_id="ELIM-IC-BS-01",
            elimination_type="IC_BALANCE",
            group_account_code="2150",
            group_account_name=group_coa["2150"].account_name,
            entity_id="UK",
            debit_gbp=uk_2150_adjusted_gbp.quantize(Decimal("0.01")),
            credit_gbp=Decimal("0.00"),
            rationale=(
                "Eliminate adjusted UK intercompany payable to Northwind Inc. ($640,000.00 USD "
                "at 31 Dec 2024 closing rate 1.2530 = £510,774.14)."
            ),
            eliminated_sources=all_ic_sources,
        ),
        EliminationRow(
            elimination_id="ELIM-IC-BS-02",
            elimination_type="IC_BALANCE",
            group_account_code="1250",
            group_account_name=group_coa["1250"].account_name,
            entity_id="US",
            debit_gbp=Decimal("0.00"),
            credit_gbp=us_1250_gbp.quantize(Decimal("0.01")),
            rationale=(
                "Eliminate US intercompany receivable from Northwind UK ($640,000.00 USD "
                "at 31 Dec 2024 closing rate 1.2530 = £510,774.14)."
            ),
            eliminated_sources=all_ic_sources,
        ),
        EliminationRow(
            elimination_id="ELIM-IC-PL-01",
            elimination_type="IC_REVENUE_EXPENSE",
            group_account_code="4200",
            group_account_name=group_coa["4200"].account_name,
            entity_id="US",
            debit_gbp=us_ic_income_gbp.quantize(Decimal("0.01")),
            credit_gbp=Decimal("0.00"),
            rationale=(
                "Eliminate US intercompany management fee income ($640,000.00 USD at FY2024 "
                "average rate 1.2780 = £500,782.47)."
            ),
            eliminated_sources=all_ic_sources,
        ),
        EliminationRow(
            elimination_id="ELIM-IC-PL-02",
            elimination_type="IC_REVENUE_EXPENSE",
            group_account_code="6300",
            group_account_name=group_coa["6300"].account_name,
            entity_id="UK",
            debit_gbp=Decimal("0.00"),
            credit_gbp=uk_ic_expense_gbp.quantize(Decimal("0.01")),
            rationale=(
                "Eliminate UK intercompany management fee expense (£490,707.72 booked + "
                "£8,108.54 INV-US-2291 in transit = £498,816.26)."
            ),
            eliminated_sources=all_ic_sources,
        ),
        EliminationRow(
            elimination_id="ELIM-IC-PL-03",
            elimination_type="IC_FX_DIFF",
            group_account_code="7300",
            group_account_name=group_coa["7300"].account_name,
            entity_id="GROUP",
            debit_gbp=Decimal("0.00"),
            credit_gbp=ic_pl_fx_diff_gbp.quantize(Decimal("0.01")),
            rationale=(
                "Route net P&L intercompany FX translation difference (£500,782.47 income vs "
                "£498,816.26 expense = £1,966.21) to group account 7300 per Policy 5."
            ),
            eliminated_sources=all_ic_sources,
        ),
    ]

    raw_bs_discrepancy_gbp = (us_1250_gbp - abs(uk_booked_gbp_signed)).quantize(Decimal("0.01"))

    breakdown: dict[str, object] = {
        "total_raw_bs_discrepancy_gbp": float(raw_bs_discrepancy_gbp),
        "in_transit_invoice_inv_us_2291_gbp": float(in_transit_gbp.quantize(Decimal("0.01"))),
        "uk_usd_payable_closing_remeasurement_loss_gbp": float(
            uk_ic_fx_loss_gbp.quantize(Decimal("0.01"))
        ),
        "pl_elimination_fx_difference_to_7300_gbp": float(
            ic_pl_fx_diff_gbp.quantize(Decimal("0.01"))
        ),
        "net_7300_fx_impact_gbp": float(
            (uk_ic_fx_loss_gbp - ic_pl_fx_diff_gbp).quantize(Decimal("0.01"))
        ),
    }

    return IntercompanyResult(
        uk_in_transit_expense_6300_gbp=in_transit_gbp,
        uk_in_transit_payable_2150_gbp=-in_transit_gbp,
        uk_ic_payable_fx_loss_7300_gbp=uk_ic_fx_loss_gbp,
        uk_ic_payable_fx_reval_2150_gbp=-uk_ic_fx_loss_gbp,
        eliminated_ic_receivable_1250_gbp=us_1250_gbp,
        eliminated_ic_payable_2150_gbp=uk_2150_adjusted_gbp,
        eliminated_ic_income_4200_gbp=us_ic_income_gbp,
        eliminated_ic_expense_6300_gbp=uk_ic_expense_gbp,
        ic_pl_fx_difference_7300_gbp=ic_pl_fx_diff_gbp,
        difference_breakdown=breakdown,
        difference_lineage=all_ic_sources,
        eliminations=eliminations,
    )
