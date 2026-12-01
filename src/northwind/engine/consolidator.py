from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from northwind.audit.issue_tracker import IssueTracker
from northwind.contracts.inputs import GroupCoaAccount, ManualJournalEntry, NormalizedTbLine
from northwind.contracts.lineage import SourceLineage
from northwind.contracts.outputs import (
    ConsolidatedTBRow,
    ControlFiguresOutput,
    ControlFigureValue,
    EliminationRow,
    JournalDecisionRecord,
)
from northwind.engine.acquisition import process_india_acquisition_and_carveout
from northwind.engine.fx import FxEngine
from northwind.engine.intercompany import reconcile_and_eliminate_intercompany
from northwind.engine.journals import SemanticJournalClassifier, evaluate_manual_journals
from northwind.ingest.loader import DataBundle
from northwind.validation.coa_validator import resolve_entity_coa_mappings
from northwind.validation.subledger_check import validate_subledger_controls

TWO_DP = Decimal("0.01")
CENT = Decimal("0.01")


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _reconcile_rounded_sum(
    raw_values: dict[str, Decimal],
    target_rounded_total: Decimal,
    preferred_keys: list[str],
) -> dict[str, Decimal]:
    """
    Round each account's full-precision Decimal independently to 2dp, then adjust a single
    anchor account by +/-0.01 GBP (if needed) so the sum of rounded account rows equals
    the exact rounded target total without altering underlying unrounded math.
    """
    rounded = {k: _q2(v) for k, v in raw_values.items()}
    diff = _q2(target_rounded_total - sum(rounded.values(), Decimal("0.00")))
    steps = int((diff / CENT).to_integral_value(rounding=ROUND_HALF_UP))
    if steps == 0:
        return rounded

    step_unit = CENT if steps > 0 else -CENT
    remaining = abs(steps)
    ordered_keys = [k for k in preferred_keys if k in rounded] + [
        k for k in sorted(rounded.keys()) if k not in preferred_keys
    ]
    for k in ordered_keys:
        if remaining == 0:
            break
        rounded[k] = _q2(rounded[k] + step_unit)
        remaining -= 1
    return rounded


@dataclass(frozen=True)
class ConsolidationOutputBundle:
    """Complete in-memory deterministic consolidation result prior to file serialization."""

    tb_rows: list[ConsolidatedTBRow]
    eliminations: list[EliminationRow]
    issues: IssueTracker
    journal_decisions: list[JournalDecisionRecord]
    control_figures: ControlFiguresOutput
    opening_equity_by_account: dict[str, Decimal]
    group_revenue_gbp: Decimal
    group_profit_gbp: Decimal
    profit_owners_gbp: Decimal
    profit_nci_gbp: Decimal
    nci_closing_gbp: Decimal
    goodwill_closing_gbp: Decimal
    translation_reserve_opening_gbp: Decimal
    translation_reserve_movement_gbp: Decimal
    translation_reserve_closing_gbp: Decimal
    total_assets_gbp: Decimal
    total_liabilities_gbp: Decimal
    total_equity_gbp: Decimal


def run_consolidation(
    bundle: DataBundle,
    semantic_classifier: Optional[SemanticJournalClassifier] = None,
) -> ConsolidationOutputBundle:
    """
    Execute the full deterministic-first consolidation pipeline for Northwind Group (FY2024).
    All intermediate arithmetic retains full Decimal precision; rounding to 2dp occurs at
    reporting boundaries with exact tie-out reconciliation on rounded rows/totals.
    """
    issues = IssueTracker()
    fx = FxEngine(bundle.fx_rates, issues)

    # 1. COA Mapping Resolution
    resolved_mappings: dict[str, dict[str, str]] = {
        ent_id: resolve_entity_coa_mappings(
            entity_id=ent_id,
            tb_lines=bundle.trial_balances[ent_id],
            mapping_rules=bundle.mappings.get(ent_id, []),
            group_coa=bundle.group_coa,
            issues=issues,
        )
        for ent_id in ("US", "UK", "IN")
    }

    # 2. Subledger Tie-Out
    validate_subledger_controls(
        bundle.trial_balances, resolved_mappings, bundle.subledger_controls, issues
    )

    # 3. Manual Journal Gatekeeper (Policy 6)
    je_gate = evaluate_manual_journals(
        journals=bundle.manual_journals,
        entities=bundle.entities,
        group_coa=bundle.group_coa,
        resolved_mappings=resolved_mappings,
        issues=issues,
        semantic_classifier=semantic_classifier,
    )

    us_closing = fx.get_rate("GBP", "USD", "closing").rate
    us_avg = fx.get_rate("GBP", "USD", "average").rate
    assert us_closing is not None and us_avg is not None

    opening_equity_credit: dict[str, Decimal] = {
        rec.group_account: rec.amount_gbp for rec in bundle.prior_year_equity
    }
    opening_equity_lineage: dict[str, list[SourceLineage]] = {}
    for rec in bundle.prior_year_equity:
        opening_equity_lineage.setdefault(rec.group_account, []).append(rec.lineage)

    us_gbp: dict[str, Decimal] = {}
    uk_gbp: dict[str, Decimal] = {}
    in_gbp: dict[str, Decimal] = {}
    adj_gbp: dict[str, Decimal] = {}
    elim_gbp: dict[str, Decimal] = {}
    lineage_map: dict[str, list[SourceLineage]] = {}

    def _add_lineage(grp: str, items: list[SourceLineage]) -> None:
        lineage_map.setdefault(grp, []).extend(items)

    # 4a. Translate US Trial Balance (USD -> GBP) at full precision
    for row in bundle.trial_balances["US"]:
        grp = row.local_code
        acct = bundle.group_coa[grp]
        if acct.statement == "BS" and acct.account_type in ("Asset", "Liability"):
            val_gbp = row.signed_amount / us_closing
            us_gbp[grp] = us_gbp.get(grp, Decimal("0.00")) + val_gbp
            _add_lineage(grp, [row.lineage.with_step("US_BS_CLOSING")])
        elif acct.statement == "PL":
            val_gbp = row.signed_amount / us_avg
            us_gbp[grp] = us_gbp.get(grp, Decimal("0.00")) + val_gbp
            _add_lineage(grp, [row.lineage.with_step("US_PL_AVG")])
        elif acct.account_type == "Equity":
            _add_lineage(grp, [row.lineage.with_step("US_EQ_HISTORICAL_ANCHORED")])

    # 4b. UK Trial Balance (already in GBP; UK 2310 remapped to 2300)
    for row in bundle.trial_balances["UK"]:
        grp = resolved_mappings["UK"][row.local_code]
        uk_gbp[grp] = uk_gbp.get(grp, Decimal("0.00")) + row.signed_amount
        _add_lineage(grp, [row.lineage.with_step("UK_GBP_LEDGER")])

    # 4c. UK Foreign Currency Monetary Item Check (Policy 3: 1210 SGD bank)
    sgd_check = fx.remeasure_foreign_monetary_items(bundle.trial_balances["UK"])
    if sgd_check["sgd_lineage"]:
        _add_lineage("1100", sgd_check["sgd_lineage"])  # type: ignore[arg-type]

    # 4d. Apply valid posted manual journals for US and UK into adjustments_gbp
    for je in je_gate.posted_entries:
        if je.entity_id == "IN":
            continue
        ent_map = resolved_mappings.get(je.entity_id, {})
        for line in je.lines:
            grp = ent_map.get(line.account_code, line.account_code)
            acct = bundle.group_coa[grp]
            if je.currency == "GBP":
                val_gbp = line.signed_amount
            elif je.currency == "USD":
                rate = us_closing if acct.statement == "BS" else us_avg
                val_gbp = line.signed_amount / rate
            else:
                raise ValueError(f"Unexpected journal currency {je.currency} on {je.journal_id}")

            adj_gbp[grp] = adj_gbp.get(grp, Decimal("0.00")) + val_gbp
            _add_lineage(grp, [je.lineage.with_step(f"POSTED_JE_{je.journal_id}")])

    # 5. India H2 Carve-Out, Goodwill, and 20% NCI (Policy 2 & Policy 4)
    us_inv_in_row = next(r for r in bundle.trial_balances["US"] if r.local_code == "1610")
    acq_res = process_india_acquisition_and_carveout(
        india_entity=bundle.entities["IN"],
        in_tb_lines=bundle.trial_balances["IN"],
        in_monthly_pl=bundle.india_monthly_pl,
        in_mapping=resolved_mappings["IN"],
        group_coa=bundle.group_coa,
        posted_in_journals=[je for je in je_gate.posted_entries if je.entity_id == "IN"],
        us_investment_in_india_usd=us_inv_in_row.signed_amount,
        us_investment_lineage=[us_inv_in_row.lineage],
        fx=fx,
        issues=issues,
    )

    for grp, val_gbp in acq_res.in_account_balances_gbp.items():
        in_gbp[grp] = in_gbp.get(grp, Decimal("0.00")) + val_gbp
        _add_lineage(grp, acq_res.in_account_lineage.get(grp, []))

    # 6. Intercompany Reconciliation & Elimination (Policy 3 & Policy 5)
    ic_res = reconcile_and_eliminate_intercompany(
        ic_records=bundle.intercompany,
        us_tb_lines=bundle.trial_balances["US"],
        uk_tb_lines=bundle.trial_balances["UK"],
        group_coa=bundle.group_coa,
        fx=fx,
        issues=issues,
    )

    adj_gbp["6300"] = adj_gbp.get("6300", Decimal("0.00")) + ic_res.uk_in_transit_expense_6300_gbp
    adj_gbp["2150"] = adj_gbp.get("2150", Decimal("0.00")) + ic_res.uk_in_transit_payable_2150_gbp
    adj_gbp["7300"] = adj_gbp.get("7300", Decimal("0.00")) + ic_res.uk_ic_payable_fx_loss_7300_gbp
    adj_gbp["2150"] = adj_gbp.get("2150", Decimal("0.00")) + ic_res.uk_ic_payable_fx_reval_2150_gbp
    for grp in ("6300", "2150", "7300"):
        _add_lineage(grp, ic_res.difference_lineage)

    # 7. Eliminate US Investment in Northwind UK Ltd (1600 vs UK 3100, FX diff to 3300 per Policy 2)
    us_inv_uk_row = next(r for r in bundle.trial_balances["US"] if r.local_code == "1600")
    uk_sc_row = next(r for r in bundle.trial_balances["UK"] if r.local_code == "3000")
    us_inv_uk_gbp = us_inv_uk_row.signed_amount / us_closing
    uk_sc_gbp = abs(uk_sc_row.signed_amount)
    uk_inv_fx_diff_gbp = us_inv_uk_gbp - uk_sc_gbp

    uk_elim_sources = [
        us_inv_uk_row.lineage.with_step("ELIM_UK_INV"),
        uk_sc_row.lineage.with_step("ELIM_UK_SC"),
    ]
    uk_investment_elims = [
        EliminationRow(
            elimination_id="ELIM-UK-ACQ-01",
            elimination_type="INVESTMENT_EQUITY",
            group_account_code="3100",
            group_account_name=bundle.group_coa["3100"].account_name,
            entity_id="UK",
            debit_gbp=_q2(uk_sc_gbp),
            credit_gbp=Decimal("0.00"),
            rationale="Eliminate Northwind UK Ltd share capital (£1,000,000.00) on consolidation.",
            eliminated_sources=uk_elim_sources,
        ),
        EliminationRow(
            elimination_id="ELIM-UK-ACQ-02",
            elimination_type="INVESTMENT_EQUITY",
            group_account_code="1600",
            group_account_name=bundle.group_coa["1600"].account_name,
            entity_id="US",
            debit_gbp=Decimal("0.00"),
            credit_gbp=_q2(us_inv_uk_gbp),
            rationale=(
                "Eliminate Northwind Inc. investment in Northwind UK Ltd ($1,270,000.00 USD "
                "translated at 31 Dec 2024 closing rate 1.2530 = £1,013,567.44)."
            ),
            eliminated_sources=uk_elim_sources,
        ),
        EliminationRow(
            elimination_id="ELIM-UK-ACQ-03",
            elimination_type="INVESTMENT_EQUITY",
            group_account_code="3300",
            group_account_name=bundle.group_coa["3300"].account_name,
            entity_id="GROUP",
            debit_gbp=_q2(uk_inv_fx_diff_gbp),
            credit_gbp=Decimal("0.00"),
            rationale=(
                "Route USD/GBP closing translation difference on US investment in UK "
                "(£1,013,567.44 - £1,000,000.00 = £13,567.44) to Translation reserve (3300)."
            ),
            eliminated_sources=uk_elim_sources,
        ),
    ]

    all_eliminations: list[EliminationRow] = [
        *ic_res.eliminations,
        *uk_investment_elims,
        *acq_res.eliminations,
    ]

    elim_gbp["2150"] = elim_gbp.get("2150", Decimal("0.00")) + ic_res.eliminated_ic_payable_2150_gbp
    elim_gbp["1250"] = elim_gbp.get("1250", Decimal("0.00")) - ic_res.eliminated_ic_receivable_1250_gbp
    elim_gbp["4200"] = elim_gbp.get("4200", Decimal("0.00")) + ic_res.eliminated_ic_income_4200_gbp
    elim_gbp["6300"] = elim_gbp.get("6300", Decimal("0.00")) - ic_res.eliminated_ic_expense_6300_gbp
    elim_gbp["7300"] = elim_gbp.get("7300", Decimal("0.00")) - ic_res.ic_pl_fx_difference_7300_gbp

    elim_gbp["3100"] = elim_gbp.get("3100", Decimal("0.00")) + uk_sc_gbp
    elim_gbp["1600"] = elim_gbp.get("1600", Decimal("0.00")) - us_inv_uk_gbp
    elim_gbp["3300"] = elim_gbp.get("3300", Decimal("0.00")) + uk_inv_fx_diff_gbp

    in_sc_gbp = abs(in_gbp.get("3100", Decimal("0.00")))
    in_re_gbp = abs(in_gbp.get("3200", Decimal("0.00")))
    elim_gbp["3100"] = elim_gbp.get("3100", Decimal("0.00")) + in_sc_gbp
    elim_gbp["3200"] = elim_gbp.get("3200", Decimal("0.00")) + in_re_gbp
    elim_gbp["1700"] = elim_gbp.get("1700", Decimal("0.00")) + acq_res.goodwill_closing_gbp
    elim_gbp["1610"] = elim_gbp.get("1610", Decimal("0.00")) - acq_res.investment_in_india_us_gbp

    nci_completion_closing_gbp = acq_res.nci_closing_gbp - acq_res.profit_nci_gbp
    elim_gbp["3400"] = elim_gbp.get("3400", Decimal("0.00")) - nci_completion_closing_gbp

    in_consideration_closing_gbp = acq_res.goodwill_closing_gbp + (
        Decimal("4") * nci_completion_closing_gbp
    )
    in_investment_fx_to_cta = acq_res.investment_in_india_us_gbp - in_consideration_closing_gbp
    elim_gbp["3300"] = elim_gbp.get("3300", Decimal("0.00")) + in_investment_fx_to_cta

    for row in all_eliminations:
        _add_lineage(row.group_account_code, row.eliminated_sources)

    # 8. Opening Group Equity (prior_year_group.csv) & CTA movement (Policy 2)
    for acct_code in ("3100", "3200", "3300"):
        open_cr = opening_equity_credit.get(acct_code, Decimal("0.00"))
        us_gbp[acct_code] = us_gbp.get(acct_code, Decimal("0.00")) - open_cr
        _add_lineage(acct_code, opening_equity_lineage.get(acct_code, []))

    pre_cta_net = Decimal("0.00")
    for code in bundle.group_coa:
        pre_cta_net += (
            us_gbp.get(code, Decimal("0.00"))
            + uk_gbp.get(code, Decimal("0.00"))
            + in_gbp.get(code, Decimal("0.00"))
            + adj_gbp.get(code, Decimal("0.00"))
            + elim_gbp.get(code, Decimal("0.00"))
        )

    adj_gbp["3300"] = adj_gbp.get("3300", Decimal("0.00")) - pre_cta_net
    _add_lineage(
        "3300",
        [
            rec.lineage.with_step("POLICY2_CTA_MOVEMENT")
            for rec in bundle.fx_rates
            if rec.rate_type in ("opening", "average", "h2_average", "spot", "closing")
        ],
    )

    unrounded_cons: dict[str, Decimal] = {
        code: (
            us_gbp.get(code, Decimal("0.00"))
            + uk_gbp.get(code, Decimal("0.00"))
            + in_gbp.get(code, Decimal("0.00"))
            + adj_gbp.get(code, Decimal("0.00"))
            + elim_gbp.get(code, Decimal("0.00"))
        )
        for code in bundle.group_coa
    }

    group_revenue = _q2(-unrounded_cons["4100"] - unrounded_cons["4200"])
    pl_signed_unrounded = sum(
        (unrounded_cons[c] for c, a in bundle.group_coa.items() if a.statement == "PL"),
        Decimal("0.00"),
    )
    group_profit = _q2(-pl_signed_unrounded)
    profit_nci = _q2(acq_res.profit_nci_gbp)
    profit_owners = _q2(group_profit - profit_nci)

    nci_closing = _q2(nci_completion_closing_gbp + acq_res.profit_nci_gbp)
    goodwill_closing = _q2(acq_res.goodwill_closing_gbp)

    cta_opening = _q2(opening_equity_credit["3300"])
    cta_closing = _q2(-unrounded_cons["3300"])
    cta_movement = _q2(cta_closing - cta_opening)

    assets_unrounded = sum(
        (unrounded_cons[c] for c, a in bundle.group_coa.items() if a.account_type == "Asset"),
        Decimal("0.00"),
    )
    liab_credit_unrounded = -sum(
        (unrounded_cons[c] for c, a in bundle.group_coa.items() if a.account_type == "Liability"),
        Decimal("0.00"),
    )
    eq_credit_unrounded = -sum(
        (unrounded_cons[c] for c, a in bundle.group_coa.items() if a.account_type == "Equity"),
        Decimal("0.00"),
    )

    total_assets = _q2(assets_unrounded)
    total_liabilities = _q2(liab_credit_unrounded)
    total_equity = _q2(total_assets - total_liabilities)

    reconciled_cons_rounded = _reconcile_rounded_sum(
        unrounded_cons,
        Decimal("0.00"),
        preferred_keys=["3300", "3200", "1100", "6500", "7300"],
    )

    tb_rows: list[ConsolidatedTBRow] = []
    for code in sorted(bundle.group_coa.keys()):
        acct = bundle.group_coa[code]
        u = us_gbp.get(code, Decimal("0.00"))
        k = uk_gbp.get(code, Decimal("0.00"))
        i = in_gbp.get(code, Decimal("0.00"))
        a = adj_gbp.get(code, Decimal("0.00"))
        e = elim_gbp.get(code, Decimal("0.00"))

        sources = lineage_map.get(code, [])
        if not sources:
            sources = [acct.lineage.with_step("UNUSED_COA_ACCOUNT")]

        tb_rows.append(
            ConsolidatedTBRow(
                group_account_code=code,
                group_account_name=acct.account_name,
                statement=acct.statement,
                account_type=acct.account_type,
                us_gbp=_q2(u),
                uk_gbp=_q2(k),
                in_gbp=_q2(i),
                adjustments_gbp=_q2(a),
                eliminations_gbp=_q2(e),
                consolidated_gbp=reconciled_cons_rounded[code],
                source_lineage=sources,
            )
        )

    _ = _q2(eq_credit_unrounded - pl_signed_unrounded)

    rev_sources = lineage_map.get("4100", []) + lineage_map.get("4200", [])
    pl_sources = [
        src
        for c, a in bundle.group_coa.items()
        if a.statement == "PL"
        for src in lineage_map.get(c, [])
    ]
    asset_sources = [
        src
        for c, a in bundle.group_coa.items()
        if a.account_type == "Asset"
        for src in lineage_map.get(c, [])
    ]
    equity_sources = [
        src
        for c, a in bundle.group_coa.items()
        if a.account_type == "Equity"
        for src in lineage_map.get(c, [])
    ]

    control_figures = ControlFiguresOutput(
        group_revenue=ControlFigureValue(
            value=float(group_revenue),
            source_lineage=rev_sources,
        ),
        group_profit=ControlFigureValue(
            value=float(group_profit),
            source_lineage=pl_sources,
        ),
        profit_owners=ControlFigureValue(
            value=float(profit_owners),
            source_lineage=pl_sources,
        ),
        profit_nci=ControlFigureValue(
            value=float(profit_nci),
            source_lineage=acq_res.in_account_lineage.get("4100", []),
        ),
        nci_closing=ControlFigureValue(
            value=float(nci_closing),
            source_lineage=lineage_map.get("3400", []),
        ),
        goodwill_closing=ControlFigureValue(
            value=float(goodwill_closing),
            source_lineage=lineage_map.get("1700", []),
        ),
        translation_reserve_movement=ControlFigureValue(
            value=float(cta_movement),
            source_lineage=lineage_map.get("3300", []),
        ),
        total_assets=ControlFigureValue(
            value=float(total_assets),
            source_lineage=asset_sources,
        ),
        total_equity=ControlFigureValue(
            value=float(total_equity),
            source_lineage=equity_sources,
        ),
        intercompany_difference=ControlFigureValue(
            value=ic_res.difference_breakdown,
            source_lineage=ic_res.difference_lineage,
        ),
        sgd_bank_gbp=ControlFigureValue(
            value=None,
            null_reason=str(sgd_check["sgd_null_reason"]),
            source_lineage=sgd_check["sgd_lineage"],  # type: ignore[arg-type]
        ),
        journals=ControlFigureValue(
            value=je_gate.summary.model_dump(),
            source_lineage=[d.lineage for d in je_gate.decisions],
        ),
    )

    return ConsolidationOutputBundle(
        tb_rows=tb_rows,
        eliminations=all_eliminations,
        issues=issues,
        journal_decisions=je_gate.decisions,
        control_figures=control_figures,
        opening_equity_by_account=opening_equity_credit,
        group_revenue_gbp=group_revenue,
        group_profit_gbp=group_profit,
        profit_owners_gbp=profit_owners,
        profit_nci_gbp=profit_nci,
        nci_closing_gbp=nci_closing,
        goodwill_closing_gbp=goodwill_closing,
        translation_reserve_opening_gbp=cta_opening,
        translation_reserve_movement_gbp=cta_movement,
        translation_reserve_closing_gbp=cta_closing,
        total_assets_gbp=total_assets,
        total_liabilities_gbp=total_liabilities,
        total_equity_gbp=total_equity,
    )
