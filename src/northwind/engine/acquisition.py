from dataclasses import dataclass
from decimal import Decimal

from northwind.audit.issue_tracker import IssueTracker
from northwind.contracts.inputs import (
    EntityMaster,
    GroupCoaAccount,
    IndiaMonthlyPlRecord,
    ManualJournalEntry,
    NormalizedTbLine,
)
from northwind.contracts.lineage import SourceLineage
from northwind.contracts.outputs import EliminationRow
from northwind.engine.fx import FxEngine
from northwind.ingest.loader import compute_india_monthly_pl_summary

IN_CONSIDERATION_INR = Decimal("690000000.00")
IN_SHARE_CAPITAL_INR = Decimal("250000000.00")
IN_OPENING_RESERVES_INR = Decimal("410000000.00")
IN_Q1_PRE_ACQ_PROFIT_INR = Decimal("18000000.00")
IN_COMPLETION_NET_ASSETS_INR = Decimal("678000000.00")


@dataclass(frozen=True)
class IndiaConsolidationResult:
    in_account_balances_gbp: dict[str, Decimal]
    in_account_lineage: dict[str, list[SourceLineage]]
    h2_pre_je_profit_inr: Decimal
    h2_post_je_profit_inr: Decimal
    h2_post_je_profit_gbp: Decimal
    profit_nci_gbp: Decimal
    nci_at_acquisition_gbp: Decimal
    nci_translation_diff_gbp: Decimal
    nci_closing_gbp: Decimal
    goodwill_inr: Decimal
    goodwill_at_acquisition_gbp: Decimal
    goodwill_closing_gbp: Decimal
    goodwill_translation_diff_gbp: Decimal
    investment_in_india_us_gbp: Decimal
    eliminations: list[EliminationRow]


def process_india_acquisition_and_carveout(
    *,
    india_entity: EntityMaster,
    in_tb_lines: list[NormalizedTbLine],
    in_monthly_pl: list[IndiaMonthlyPlRecord],
    in_mapping: dict[str, str],
    group_coa: dict[str, GroupCoaAccount],
    posted_in_journals: list[ManualJournalEntry],
    us_investment_in_india_usd: Decimal,
    us_investment_lineage: list[SourceLineage],
    fx: FxEngine,
    issues: IssueTracker,
) -> IndiaConsolidationResult:
    monthly_summary = compute_india_monthly_pl_summary(in_monthly_pl)
    q1_profit_inr: Decimal = monthly_summary["q1_pre_acq_profit_inr"]
    h2_pre_je_profit_inr: Decimal = monthly_summary["h2_pre_je_profit_inr"]

    if q1_profit_inr != IN_Q1_PRE_ACQ_PROFIT_INR:
        raise ValueError(
            f"India Q1 profit from in_pl_monthly.csv ({q1_profit_inr}) does not match "
            f"acquisition_note.md ({IN_Q1_PRE_ACQ_PROFIT_INR})."
        )

    issues.add(
        file_name="in_pl_monthly.csv",
        line_number=2,
        entity_id="IN",
        category="NON_COTERMINOUS_PERIOD",
        disposition="assumed",
        amount_affected=q1_profit_inr,
        currency="INR",
        description=(
            f"Northwind India has a 31-Mar financial year-end and was acquired on 2024-07-01. "
            f"tb_in.csv reports 9-month FY25 YTD P&L ({monthly_summary['ytd_9m_profit_inr']:,.2f} INR), "
            f"including Q1 pre-acquisition profit of {q1_profit_inr:,.2f} INR (Apr-Jun 2024)."
        ),
        action_taken=(
            f"Carved out Q1 pre-acquisition P&L ({q1_profit_inr:,.2f} INR) into completion net assets "
            f"({IN_COMPLETION_NET_ASSETS_INR:,.2f} INR) and included only H2 post-acquisition P&L "
            f"({h2_pre_je_profit_inr:,.2f} INR pre-JE) translated at triangulated GBP/INR h2_average."
        ),
        downstream_impact=[
            "group_revenue (excludes 205,000,000.00 INR Q1 pre-acquisition revenue)",
            "group_profit & profit_nci (excludes 18,000,000.00 INR Q1 pre-acquisition profit)",
            "goodwill_closing & nci_closing (includes 18,000,000.00 INR in completion net assets)",
        ],
    )

    tb_9m_pl_signed = Decimal("0.00")
    for row in in_tb_lines:
        grp = in_mapping[row.local_code]
        if group_coa[grp].statement == "PL":
            tb_9m_pl_signed += row.signed_amount
    if -tb_9m_pl_signed != monthly_summary["ytd_9m_profit_inr"]:
        raise ValueError(
            f"tb_in.csv 9M P&L ({-tb_9m_pl_signed}) disagrees with in_pl_monthly.csv ({monthly_summary['ytd_9m_profit_inr']})."
        )

    inr_by_group: dict[str, Decimal] = {}
    lineage_by_group: dict[str, list[SourceLineage]] = {}

    for row in in_tb_lines:
        grp = in_mapping[row.local_code]
        if group_coa[grp].statement == "BS":
            inr_by_group[grp] = inr_by_group.get(grp, Decimal("0.00")) + row.signed_amount
            lineage_by_group.setdefault(grp, []).append(
                row.lineage.with_step("IN_BS_31DEC24")
            )

    # Bridge Q1 pre-acquisition profit (18,000,000 INR) into India's 3200 Reserves so
    # 31 Dec 2024 BS reserves equal completion reserves (410M + 18M = 428M INR) before ELIM-IN-ACQ-02.
    inr_by_group["3200"] = inr_by_group.get("3200", Decimal("0.00")) - q1_profit_inr
    lineage_by_group.setdefault("3200", []).extend(
        rec.lineage.with_step("IN_Q1_PRE_ACQ_TO_RESERVES")
        for rec in in_monthly_pl
        if rec.month in {"2024-04", "2024-05", "2024-06"}
    )

    h2_months = {"2024-07", "2024-08", "2024-09", "2024-10", "2024-11", "2024-12"}
    for rec in in_monthly_pl:
        if rec.month in h2_months:
            grp = in_mapping[rec.ledger_code]
            inr_by_group[grp] = inr_by_group.get(grp, Decimal("0.00")) + rec.signed_amount
            lineage_by_group.setdefault(grp, []).append(
                rec.lineage.with_step("IN_H2_CARVEOUT")
            )

    h2_je_pl_delta_signed = Decimal("0.00")
    for je in posted_in_journals:
        for line in je.lines:
            grp = in_mapping.get(line.account_code, line.account_code)
            delta = line.signed_amount
            inr_by_group[grp] = inr_by_group.get(grp, Decimal("0.00")) + delta
            lineage_by_group.setdefault(grp, []).append(
                je.lineage.with_step(f"POSTED_JE_{je.journal_id}")
            )
            if group_coa[grp].statement == "PL":
                h2_je_pl_delta_signed += delta

    h2_post_je_profit_inr = h2_pre_je_profit_inr - h2_je_pl_delta_signed

    closing_lookup = fx.get_rate("GBP", "INR", "closing")
    h2_avg_lookup = fx.get_rate("GBP", "INR", "h2_average")
    spot_lookup = fx.get_rate("GBP", "INR", "spot")
    us_closing_lookup = fx.get_rate("GBP", "USD", "closing")

    assert closing_lookup.rate is not None
    assert h2_avg_lookup.rate is not None
    assert spot_lookup.rate is not None
    assert us_closing_lookup.rate is not None

    gbp_inr_closing = closing_lookup.rate
    gbp_inr_h2_avg = h2_avg_lookup.rate
    gbp_inr_spot = spot_lookup.rate
    gbp_usd_closing = us_closing_lookup.rate

    in_gbp_by_group: dict[str, Decimal] = {}
    for grp, inr_amt in inr_by_group.items():
        if group_coa[grp].statement == "BS":
            in_gbp_by_group[grp] = inr_amt / gbp_inr_closing
            lineage_by_group[grp].extend(closing_lookup.lineage)
        else:
            in_gbp_by_group[grp] = inr_amt / gbp_inr_h2_avg
            lineage_by_group[grp].extend(h2_avg_lookup.lineage)

    h2_post_je_profit_gbp = h2_post_je_profit_inr / gbp_inr_h2_avg

    group_share = india_entity.ownership_pct / Decimal("100")
    nci_share = Decimal("1") - group_share

    goodwill_inr = IN_CONSIDERATION_INR - (group_share * IN_COMPLETION_NET_ASSETS_INR)
    goodwill_at_acq_gbp = goodwill_inr / gbp_inr_spot
    goodwill_closing_gbp = goodwill_inr / gbp_inr_closing
    goodwill_fx_diff_gbp = goodwill_closing_gbp - goodwill_at_acq_gbp

    nci_at_acq_inr = nci_share * IN_COMPLETION_NET_ASSETS_INR
    nci_at_acq_gbp = nci_at_acq_inr / gbp_inr_spot
    profit_nci_gbp = (nci_share * h2_post_je_profit_inr) / gbp_inr_h2_avg

    nci_closing_inr = nci_at_acq_inr + (nci_share * h2_post_je_profit_inr)
    nci_closing_gbp = nci_closing_inr / gbp_inr_closing
    nci_translation_diff_gbp = nci_closing_gbp - (nci_at_acq_gbp + profit_nci_gbp)

    investment_in_india_us_gbp = us_investment_in_india_usd / gbp_usd_closing

    in_sc_gbp = abs(in_gbp_by_group.get("3100", Decimal("0.00")))
    in_re_gbp = abs(in_gbp_by_group.get("3200", Decimal("0.00")))
    in_q1_profit_closing_gbp = q1_profit_inr / gbp_inr_closing
    completion_net_assets_closing_gbp = in_sc_gbp + in_re_gbp + in_q1_profit_closing_gbp

    consideration_at_closing_gbp = IN_CONSIDERATION_INR / gbp_inr_closing
    investment_fx_to_cta_gbp = investment_in_india_us_gbp - consideration_at_closing_gbp

    in_bs_sources = (
        lineage_by_group.get("3100", [])
        + lineage_by_group.get("3200", [])
        + us_investment_lineage
    )

    eliminations = [
        EliminationRow(
            elimination_id="ELIM-IN-ACQ-01",
            elimination_type="INVESTMENT_EQUITY",
            group_account_code="3100",
            group_account_name=group_coa["3100"].account_name,
            entity_id="IN",
            debit_gbp=in_sc_gbp.quantize(Decimal("0.01")),
            credit_gbp=Decimal("0.00"),
            rationale="Eliminate Northwind India share capital (250,000,000 INR) on acquisition.",
            eliminated_sources=lineage_by_group.get("3100", in_bs_sources),
        ),
        EliminationRow(
            elimination_id="ELIM-IN-ACQ-02",
            elimination_type="INVESTMENT_EQUITY",
            group_account_code="3200",
            group_account_name=group_coa["3200"].account_name,
            entity_id="IN",
            debit_gbp=(in_re_gbp + in_q1_profit_closing_gbp).quantize(Decimal("0.01")),
            credit_gbp=Decimal("0.00"),
            rationale=(
                "Eliminate Northwind India pre-acquisition reserves (410,000,000 INR opening + "
                "18,000,000 INR Q1 FY25 pre-acquisition profit)."
            ),
            eliminated_sources=lineage_by_group.get("3200", in_bs_sources),
        ),
        EliminationRow(
            elimination_id="ELIM-IN-ACQ-03",
            elimination_type="GOODWILL_NCI",
            group_account_code="1700",
            group_account_name=group_coa["1700"].account_name,
            entity_id="GROUP",
            debit_gbp=goodwill_closing_gbp.quantize(Decimal("0.01")),
            credit_gbp=Decimal("0.00"),
            rationale=(
                "Recognize Goodwill on India acquisition (147,600,000 INR retranslated at "
                "31 Dec 2024 closing rate 107.28186 per Policy 4)."
            ),
            eliminated_sources=us_investment_lineage,
        ),
        EliminationRow(
            elimination_id="ELIM-IN-ACQ-04",
            elimination_type="INVESTMENT_EQUITY",
            group_account_code="1610",
            group_account_name=group_coa["1610"].account_name,
            entity_id="US",
            debit_gbp=Decimal("0.00"),
            credit_gbp=investment_in_india_us_gbp.quantize(Decimal("0.01")),
            rationale="Eliminate Northwind Inc. cost of investment in Northwind India ($8,274,373.43).",
            eliminated_sources=us_investment_lineage,
        ),
        EliminationRow(
            elimination_id="ELIM-IN-ACQ-05",
            elimination_type="GOODWILL_NCI",
            group_account_code="3400",
            group_account_name=group_coa["3400"].account_name,
            entity_id="GROUP",
            debit_gbp=Decimal("0.00"),
            credit_gbp=(nci_share * completion_net_assets_closing_gbp).quantize(Decimal("0.01")),
            rationale=(
                "Recognize 20% Non-Controlling Interest on acquisition net assets "
                "(135,600,000 INR at 31 Dec 2024 closing rate; H2 profit share allocated in equity)."
            ),
            eliminated_sources=in_bs_sources,
        ),
        EliminationRow(
            elimination_id="ELIM-IN-ACQ-06",
            elimination_type="INVESTMENT_EQUITY",
            group_account_code="3300",
            group_account_name=group_coa["3300"].account_name,
            entity_id="GROUP",
            debit_gbp=investment_fx_to_cta_gbp.quantize(Decimal("0.01"))
            if investment_fx_to_cta_gbp > 0
            else Decimal("0.00"),
            credit_gbp=(-investment_fx_to_cta_gbp).quantize(Decimal("0.01"))
            if investment_fx_to_cta_gbp < 0
            else Decimal("0.00"),
            rationale=(
                "Route USD/INR vs GBP/USD translation difference on parent investment cost "
                "to Group Translation Reserve (account 3300) per Policy 2."
            ),
            eliminated_sources=us_investment_lineage,
        ),
    ]

    return IndiaConsolidationResult(
        in_account_balances_gbp=in_gbp_by_group,
        in_account_lineage=lineage_by_group,
        h2_pre_je_profit_inr=h2_pre_je_profit_inr,
        h2_post_je_profit_inr=h2_post_je_profit_inr,
        h2_post_je_profit_gbp=h2_post_je_profit_gbp,
        profit_nci_gbp=profit_nci_gbp,
        nci_at_acquisition_gbp=nci_at_acq_gbp,
        nci_translation_diff_gbp=nci_translation_diff_gbp,
        nci_closing_gbp=nci_closing_gbp,
        goodwill_inr=goodwill_inr,
        goodwill_at_acquisition_gbp=goodwill_at_acq_gbp,
        goodwill_closing_gbp=goodwill_closing_gbp,
        goodwill_translation_diff_gbp=goodwill_fx_diff_gbp,
        investment_in_india_us_gbp=investment_in_india_us_gbp,
        eliminations=eliminations,
    )
