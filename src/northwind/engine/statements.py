from decimal import Decimal

from northwind.contracts.outputs import (
    ConsolidatedTBRow,
    FinancialStatementOutput,
    StatementLineItem,
)
from northwind.engine.consolidator import ConsolidationOutputBundle


def build_financial_statements(
    result: ConsolidationOutputBundle,
) -> dict[str, FinancialStatementOutput]:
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
            amt = override_amount.quantize(Decimal("0.01"))
        else:
            raw = sum((by_code[c].consolidated_gbp for c in codes), Decimal("0.00"))
            amt = (-raw if flip_sign else raw).quantize(Decimal("0.01"))
        lineage = [src for c in codes for src in by_code[c].source_lineage]
        return StatementLineItem(
            line_code=line_code,
            label=label,
            amount_gbp=amt,
            group_accounts=codes,
            source_lineage=lineage,
        )

    rev_line = _line("PL-REV", "Revenue", ["4100", "4200"], flip_sign=True)
    cogs_line = _line("PL-COGS", "Cost of sales", ["5100"], flip_sign=True)
    gross_profit_amt = (rev_line.amount_gbp or Decimal("0.00")) + (
        cogs_line.amount_gbp or Decimal("0.00")
    )
    gross_profit_line = StatementLineItem(
        line_code="PL-GP",
        label="Gross profit",
        amount_gbp=gross_profit_amt.quantize(Decimal("0.01")),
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
    total_opex_amt = sum((item.amount_gbp or Decimal("0.00") for item in opex_items), Decimal("0.00"))
    op_profit_amt = (gross_profit_amt + total_opex_amt).quantize(Decimal("0.01"))
    op_profit_line = StatementLineItem(
        line_code="PL-EBIT",
        label="Operating profit",
        amount_gbp=op_profit_amt,
        group_accounts=["4100", "4200", "5100", "6100", "6200", "6300", "6400", "6500", "7300"],
        source_lineage=gross_profit_line.source_lineage
        + [s for item in opex_items for s in item.source_lineage],
    )

    fin_line = _line("PL-FIN", "Finance costs", ["7100"], flip_sign=True)
    pbt_amt = (op_profit_amt + (fin_line.amount_gbp or Decimal("0.00"))).quantize(Decimal("0.01"))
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
        validation_passed=(
            (pbt_amt + (tax_line.amount_gbp or Decimal("0.00"))).quantize(Decimal("0.01"))
            == result.group_profit_gbp
            and (result.profit_owners_gbp + result.profit_nci_gbp) == result.group_profit_gbp
        ),
    )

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

    closing_re_amt = (
        result.opening_equity_by_account["3200"] + result.profit_owners_gbp
    ).quantize(Decimal("0.01"))
    equity_items = [
        _line(
            "BS-SC",
            "Share capital",
            ["3100"],
            override_amount=result.opening_equity_by_account["3100"],
        ),
        _line(
            "BS-RE",
            "Retained earnings",
            ["3200"],
            override_amount=closing_re_amt,
        ),
        _line(
            "BS-CTA",
            "Translation reserve",
            ["3300"],
            override_amount=result.translation_reserve_closing_gbp,
        ),
        _line(
            "BS-NCI",
            "Non-controlling interest",
            ["3400"],
            override_amount=result.nci_closing_gbp,
        ),
    ]
    total_equity_line = StatementLineItem(
        line_code="BS-TOT-EQ",
        label="Total equity",
        amount_gbp=result.total_equity_gbp,
        group_accounts=["3100", "3200", "3300", "3400"],
        source_lineage=[s for item in equity_items for s in item.source_lineage],
    )

    bs_balanced = result.total_assets_gbp == (result.total_liabilities_gbp + result.total_equity_gbp)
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

    open_sc = result.opening_equity_by_account["3100"].quantize(Decimal("0.01"))
    open_re = result.opening_equity_by_account["3200"].quantize(Decimal("0.01"))
    open_cta = result.translation_reserve_opening_gbp
    open_nci = result.opening_equity_by_account["3400"].quantize(Decimal("0.01"))
    open_total = (open_sc + open_re + open_cta + open_nci).quantize(Decimal("0.01"))

    nci_acq_recognition = (result.nci_closing_gbp - result.profit_nci_gbp).quantize(Decimal("0.01"))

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
            amount_gbp=result.profit_owners_gbp,
            group_accounts=["3200"],
            source_lineage=owners_profit_line.source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-MOV-PROFIT-NCI",
            label="Profit for the year attributable to non-controlling interest",
            amount_gbp=result.profit_nci_gbp,
            group_accounts=["3400"],
            source_lineage=nci_profit_line.source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-MOV-CTA",
            label="Foreign currency translation differences (movement in year)",
            amount_gbp=result.translation_reserve_movement_gbp,
            group_accounts=["3300"],
            source_lineage=by_code["3300"].source_lineage,
        ),
        StatementLineItem(
            line_code="EQ-MOV-NCI-ACQ",
            label="Non-controlling interest arising on acquisition of Northwind India Pvt Ltd",
            amount_gbp=nci_acq_recognition,
            group_accounts=["3400"],
            source_lineage=by_code["3400"].source_lineage,
        ),
    ]

    closing_row = equity_items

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
            "closing_total_equity": total_equity_line,
        },
        validation_passed=(
            (
                open_total
                + result.profit_owners_gbp
                + result.profit_nci_gbp
                + result.translation_reserve_movement_gbp
                + nci_acq_recognition
            ).quantize(Decimal("0.01"))
            == result.total_equity_gbp
        ),
    )

    return {
        "balance_sheet": balance_sheet,
        "profit_and_loss": pnl,
        "changes_in_equity": changes_in_equity,
    }
