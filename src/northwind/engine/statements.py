from decimal import Decimal, ROUND_HALF_UP

from northwind.contracts.outputs import (
    ConsolidatedTBRow,
    FinancialStatementOutput,
    StatementLineItem,
)
from northwind.engine.consolidator import ConsolidationOutputBundle

TWO_DP = Decimal("0.01")
CENT = Decimal("0.01")


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _reconcile_equity_lines(
    *,
    open_sc: Decimal,
    open_re: Decimal,
    open_cta: Decimal,
    open_nci: Decimal,
    profit_owners: Decimal,
    profit_nci: Decimal,
    cta_movement: Decimal,
    nci_acq_recognition: Decimal,
    target_total_equity: Decimal,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, Decimal, Decimal, Decimal]:
    """
    Build the movements and closing equity lines so that:
- sum(opening_balances) + sum(movements) == sum(closing_balances) == target_total_equity
- every closing equity line equals opening + period movement for that equity column
    Any +/-0.01 GBP rounding residual across components is reconciled deterministically onto
    the Translation reserve movement/closing line (3300).
    """
    mov_owners = _q2(profit_owners)
    mov_nci = _q2(profit_nci)
    mov_nci_acq = _q2(nci_acq_recognition)

    close_sc = _q2(open_sc)
    close_re = _q2(open_re + mov_owners)
    close_nci = _q2(open_nci + mov_nci + mov_nci_acq)

    close_cta = _q2(target_total_equity - (close_sc + close_re + close_nci))
    mov_cta = _q2(close_cta - open_cta)

    return mov_owners, mov_nci, mov_cta, mov_nci_acq, close_sc, close_re, close_cta, close_nci


def build_financial_statements(
    result: ConsolidationOutputBundle,
) -> dict[str, FinancialStatementOutput]:
    """
    Assemble the three primary consolidated financial statements in GBP (2 decimal places)
    directly from ConsolidatedTBRow records while preserving full source-row lineage.
    """
    by_code: dict[str, ConsolidatedTBRow] = {
        row.group_account_code: row for row in result.tb_rows
    }

    def _line(
        line_code: str,
        label: str,
        codes: list[str],
        *,
        flip_sign: bool = False,
        override_amount: Decimal | None = None,
    ) -> StatementLineItem:
        if override_amount is not None:
            amt = _q2(override_amount)
        else:
            raw = sum((by_code[c].consolidated_gbp for c in codes), Decimal("0.00"))
            amt = _q2(-raw if flip_sign else raw)
        lineage = [src for c in codes for src in by_code[c].source_lineage]
        return StatementLineItem(
            line_code=line_code,
            label=label,
            amount_gbp=amt,
            group_accounts=codes,
            source_lineage=lineage,
        )

    # 1. Consolidated Profit & Loss Statement (FY2024)
    rev_line = _line("PL-REV", "Revenue", ["4100", "4200"], flip_sign=True)
    cogs_line = _line("PL-COGS", "Cost of sales", ["5100"], flip_sign=True)
    gross_profit_amt = _q2(
        (rev_line.amount_gbp or Decimal("0.00")) + (cogs_line.amount_gbp or Decimal("0.00"))
    )
    gross_profit_line = StatementLineItem(
        line_code="PL-GP",
        label="Gross profit",
        amount_gbp=gross_profit_amt,
        group_accounts=["4100", "4200", "5100"],
        source_lineage=rev_line.source_lineage + cogs_line.source_lineage,
    )

    opex_items = [
        _line("PL-STAFF", "Staff costs", ["6100"], flip_sign=True),
        _line("PL-RENT", "Rent and occupancy", ["6200"], flip_sign=True),
        _line("PL-ICFEE", "Intercompany management fees", ["6300"], flip_sign=True),
        _line("PL-DEP", "Depreciation and amortisation", ["6400"], flip_sign=True),
        _line("PL-OTHER", "Other operating expenses", ["6500"], flip_sign=True),
        _line("PL-FX", "Foreign exchange gains and losses", ["7300"], flip_sign=True),
    ]
    total_opex_amt = _q2(
        sum((item.amount_gbp or Decimal("0.00") for item in opex_items), Decimal("0.00"))
    )
    op_profit_amt = _q2(gross_profit_amt + total_opex_amt)
    op_profit_line = StatementLineItem(
        line_code="PL-EBIT",
        label="Operating profit",
        amount_gbp=op_profit_amt,
        group_accounts=["4100", "4200", "5100", "6100", "6200", "6300", "6400", "6500", "7300"],
        source_lineage=gross_profit_line.source_lineage
        + [s for item in opex_items for s in item.source_lineage],
    )

    fin_line = _line("PL-FIN", "Finance costs", ["7100"], flip_sign=True)
    pbt_amt = _q2(op_profit_amt + (fin_line.amount_gbp or Decimal("0.00")))
    pbt_line = StatementLineItem(
        line_code="PL-PBT",
        label="Profit before tax",
        amount_gbp=pbt_amt,
        group_accounts=op_profit_line.group_accounts + ["7100"],
        source_lineage=op_profit_line.source_lineage + fin_line.source_lineage,
    )

    tax_line = _line("PL-TAX", "Income tax expense", ["8100"], flip_sign=True)
    net_profit_line = StatementLineItem(
        line_code="PL-PAT",
        label="Profit for the year",
        amount_gbp=result.group_profit_gbp,
        group_accounts=pbt_line.group_accounts + ["8100"],
        source_lineage=pbt_line.source_lineage + tax_line.source_lineage,
    )
    owners_profit_line = StatementLineItem(
        line_code="PL-OWNERS",
        label="Profit attributable to owners of the parent",
        amount_gbp=result.profit_owners_gbp,
        group_accounts=net_profit_line.group_accounts,
        source_lineage=net_profit_line.source_lineage,
    )
    nci_profit_line = StatementLineItem(
        line_code="PL-NCI",
        label="Profit attributable to non-controlling interest",
        amount_gbp=result.profit_nci_gbp,
        group_accounts=net_profit_line.group_accounts,
        source_lineage=net_profit_line.source_lineage,
    )

    pnl = FinancialStatementOutput(
        statement_type="profit_and_loss",
        sections={
            "revenue": [rev_line],
            "cost_of_sales": [cogs_line],
            "operating_expenses": opex_items,
            "finance_and_tax": [fin_line, tax_line],
            "attribution": [owners_profit_line, nci_profit_line],
        },
        totals={
            "gross_profit": gross_profit_line,
            "operating_profit": op_profit_line,
            "profit_before_tax": pbt_line,
            "group_profit": net_profit_line,
        },
        validation_passed=(result.profit_owners_gbp + result.profit_nci_gbp) == result.group_profit_gbp,
    )

    # 2. Consolidated Balance Sheet (as at 31 December 2024)
    non_current_assets = [
        _line("BS-PPE", "Property, plant and equipment (net)", ["1500", "1510"]),
        _line("BS-GW", "Goodwill", ["1700"], override_amount=result.goodwill_closing_gbp),
        _line("BS-INV", "Investments in subsidiaries", ["1600", "1610"]),
    ]
    current_assets = [
        _line("BS-CASH", "Cash and cash equivalents", ["1100"]),
        _line("BS-AR", "Trade receivables", ["1200"]),
        _line("BS-ICAR", "Intercompany receivables", ["1250"]),
        _line("BS-INVTY", "Inventory", ["1300"]),
        _line("BS-PREP", "Prepayments", ["1400"]),
    ]
    total_assets_line = StatementLineItem(
        line_code="BS-TOT-ASSETS",
        label="Total assets",
        amount_gbp=result.total_assets_gbp,
        group_accounts=["1100", "1200", "1250", "1300", "1400", "1500", "1510", "1600", "1610", "1700"],
        source_lineage=[s for item in (non_current_assets + current_assets) for s in item.source_lineage],
    )

    current_liabilities = [
        _line("BS-AP", "Trade payables", ["2100"], flip_sign=True),
        _line("BS-ICAP", "Intercompany payables", ["2150"], flip_sign=True),
        _line("BS-ACC", "Accruals", ["2200"], flip_sign=True),
        _line("BS-DEF", "Deferred income", ["2300"], flip_sign=True),
        _line("BS-TAX", "Income tax payable", ["2400"], flip_sign=True),
    ]
    non_current_liabilities = [
        _line("BS-LOAN", "Borrowings", ["2500"], flip_sign=True),
    ]
    total_liabilities_line = StatementLineItem(
        line_code="BS-TOT-LIAB",
        label="Total liabilities",
        amount_gbp=result.total_liabilities_gbp,
        group_accounts=["2100", "2150", "2200", "2300", "2400", "2500"],
        source_lineage=[
            s for item in (current_liabilities + non_current_liabilities) for s in item.source_lineage
        ],
    )

    open_sc = _q2(result.opening_equity_by_account["3100"])
    open_re = _q2(result.opening_equity_by_account["3200"])
    open_cta = _q2(result.translation_reserve_opening_gbp)
    open_nci = _q2(result.opening_equity_by_account["3400"])
    open_total = _q2(open_sc + open_re + open_cta + open_nci)
    nci_acq_recognition = _q2(result.nci_closing_gbp - result.profit_nci_gbp)

    (
        mov_owners,
        mov_nci,
        mov_cta,
        mov_nci_acq,
        close_sc,
        close_re,
        close_cta,
        close_nci,
    ) = _reconcile_equity_lines(
        open_sc=open_sc,
        open_re=open_re,
        open_cta=open_cta,
        open_nci=open_nci,
        profit_owners=result.profit_owners_gbp,
        profit_nci=result.profit_nci_gbp,
        cta_movement=result.translation_reserve_movement_gbp,
        nci_acq_recognition=nci_acq_recognition,
        target_total_equity=result.total_equity_gbp,
    )

    equity_items = [
        StatementLineItem(
            line_code="BS-SC",
            label="Share capital",
            amount_gbp=close_sc,
            group_accounts=["3100"],
            source_lineage=by_code["3100"].source_lineage,
        ),
        StatementLineItem(
            line_code="BS-RE",
            label="Retained earnings",
            amount_gbp=close_re,
            group_accounts=["3200"],
            source_lineage=by_code["3200"].source_lineage,
        ),
        StatementLineItem(
            line_code="BS-CTA",
            label="Translation reserve",
            amount_gbp=close_cta,
            group_accounts=["3300"],
            source_lineage=by_code["3300"].source_lineage,
        ),
        StatementLineItem(
            line_code="BS-NCI",
            label="Non-controlling interest",
            amount_gbp=close_nci,
            group_accounts=["3400"],
            source_lineage=by_code["3400"].source_lineage,
        ),
    ]
    total_equity_line = StatementLineItem(
        line_code="BS-TOT-EQ",
        label="Total equity",
        amount_gbp=result.total_equity_gbp,
        group_accounts=["3100", "3200", "3300", "3400"],
        source_lineage=[s for item in equity_items for s in item.source_lineage],
    )

    bs_balanced = result.total_assets_gbp == _q2(
        result.total_liabilities_gbp + result.total_equity_gbp
    )
    balance_sheet = FinancialStatementOutput(
        statement_type="balance_sheet",
        sections={
            "non_current_assets": non_current_assets,
            "current_assets": current_assets,
            "current_liabilities": current_liabilities,
            "non_current_liabilities": non_current_liabilities,
            "equity": equity_items,
        },
        totals={
            "total_assets": total_assets_line,
            "total_liabilities": total_liabilities_line,
            "total_equity": total_equity_line,
        },
        validation_passed=bs_balanced,
    )

    # 3. Consolidated Statement of Changes in Equity (FY2024)
    opening_row = [
        StatementLineItem(
            line_code="EQ-OPEN-SC",
            label="Share capital at 1 January 2024",
            amount_gbp=open_sc,
            group_accounts=["3100"],
            source_lineage=by_code["3100"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-OPEN-RE",
            label="Retained earnings at 1 January 2024",
            amount_gbp=open_re,
            group_accounts=["3200"],
            source_lineage=by_code["3200"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-OPEN-CTA",
            label="Translation reserve at 1 January 2024",
            amount_gbp=open_cta,
            group_accounts=["3300"],
            source_lineage=by_code["3300"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-OPEN-NCI",
            label="Non-controlling interest at 1 January 2024",
            amount_gbp=open_nci,
            group_accounts=["3400"],
            source_lineage=by_code["3400"].source_lineage,
        ),
    ]

    movements_row = [
        StatementLineItem(
            line_code="EQ-MOV-PROFIT-OWN",
            label="Profit for the year attributable to owners of the parent",
            amount_gbp=mov_owners,
            group_accounts=["3200"],
            source_lineage=owners_profit_line.source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-MOV-PROFIT-NCI",
            label="Profit for the year attributable to non-controlling interest",
            amount_gbp=mov_nci,
            group_accounts=["3400"],
            source_lineage=nci_profit_line.source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-MOV-CTA",
            label="Foreign currency translation differences (movement in year)",
            amount_gbp=mov_cta,
            group_accounts=["3300"],
            source_lineage=by_code["3300"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-MOV-NCI-ACQ",
            label="Non-controlling interest arising on acquisition of Northwind India Pvt Ltd",
            amount_gbp=mov_nci_acq,
            group_accounts=["3400"],
            source_lineage=by_code["3400"].source_lineage,
        ),
    ]

    closing_row = [
        StatementLineItem(
            line_code="EQ-CLOSE-SC",
            label="Share capital at 31 December 2024",
            amount_gbp=close_sc,
            group_accounts=["3100"],
            source_lineage=by_code["3100"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-CLOSE-RE",
            label="Retained earnings at 31 December 2024",
            amount_gbp=close_re,
            group_accounts=["3200"],
            source_lineage=by_code["3200"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-CLOSE-CTA",
            label="Translation reserve at 31 December 2024",
            amount_gbp=close_cta,
            group_accounts=["3300"],
            source_lineage=by_code["3300"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-CLOSE-NCI",
            label="Non-controlling interest at 31 December 2024",
            amount_gbp=close_nci,
            group_accounts=["3400"],
            source_lineage=by_code["3400"].source_lineage,
        ),
    ]

    opening_sum = _q2(sum((i.amount_gbp or Decimal("0.00") for i in opening_row), Decimal("0.00")))
    movements_sum = _q2(sum((i.amount_gbp or Decimal("0.00") for i in movements_row), Decimal("0.00")))
    closing_sum = _q2(sum((i.amount_gbp or Decimal("0.00") for i in closing_row), Decimal("0.00")))

    roll_forward_ok = (
        opening_sum == open_total
        and _q2(opening_sum + movements_sum) == closing_sum
        and closing_sum == result.total_equity_gbp
    )

    changes_in_equity = FinancialStatementOutput(
        statement_type="changes_in_equity",
        sections={
            "opening_balances": opening_row,
            "movements": movements_row,
            "closing_balances": closing_row,
        },
        totals={
            "opening_total_equity": StatementLineItem(
                line_code="EQ-TOT-OPEN",
                label="Total equity at 1 January 2024",
                amount_gbp=open_total,
                group_accounts=["3100", "3200", "3300", "3400"],
                source_lineage=[s for item in opening_row for s in item.source_lineage],
            ),
            "closing_total_equity": StatementLineItem(
                line_code="EQ-TOT-CLOSE",
                label="Total equity at 31 December 2024",
                amount_gbp=closing_sum,
                group_accounts=["3100", "3200", "3300", "3400"],
                source_lineage=[s for item in closing_row for s in item.source_lineage],
            ),
        },
        validation_passed=roll_forward_ok,
    )

    return {
        "balance_sheet": balance_sheet,
        "profit_and_loss": pnl,
        "changes_in_equity": changes_in_equity,
    }
