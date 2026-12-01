from decimal import Decimal
from typing import Any, Literal, Optional
from pydantic import Field, model_validator

from northwind.contracts.lineage import SourceLineage, StrictBase


class ConsolidatedTBRow(StrictBase):
    """Row contract for output/consolidated_tb.csv."""

    group_account_code: str
    group_account_name: str
    statement: Literal["BS", "PL"]
    account_type: Literal["Asset", "Liability", "Equity", "Revenue", "Expense"]
    us_gbp: Decimal
    uk_gbp: Decimal
    in_gbp: Decimal
    adjustments_gbp: Decimal
    eliminations_gbp: Decimal
    consolidated_gbp: Decimal
    source_lineage: list[SourceLineage] = Field(min_length=1)


class EliminationRow(StrictBase):
    """Row contract for output/eliminations.csv."""

    elimination_id: str
    elimination_type: Literal[
        "IC_BALANCE",
        "IC_REVENUE_EXPENSE",
        "IC_FX_DIFF",
        "INVESTMENT_EQUITY",
        "GOODWILL_NCI",
    ]
    group_account_code: str
    group_account_name: str
    entity_id: str
    debit_gbp: Decimal = Field(ge=Decimal("0.00"))
    credit_gbp: Decimal = Field(ge=Decimal("0.00"))
    rationale: str
    eliminated_sources: list[SourceLineage] = Field(min_length=1)

    @model_validator(mode="after")
    def exactly_one_side_nonzero(self) -> "EliminationRow":
        if (self.debit_gbp > 0) == (self.credit_gbp > 0):
            raise ValueError("EliminationRow must have strictly one non-zero debit or credit side.")
        return self


class StatementLineItem(StrictBase):
    """Line item inside balance_sheet.json, profit_and_loss.json, and changes_in_equity.json."""

    line_code: str
    label: str
    amount_gbp: Optional[Decimal]
    null_reason: Optional[str] = None
    group_accounts: list[str]
    source_lineage: list[SourceLineage]


class FinancialStatementOutput(StrictBase):
    """Top-level contract for each JSON financial statement."""

    statement_type: Literal["balance_sheet", "profit_and_loss", "changes_in_equity"]
    reporting_currency: Literal["GBP"] = "GBP"
    period_ended: Literal["2024-12-31"] = "2024-12-31"
    sections: dict[str, list[StatementLineItem]]
    totals: dict[str, StatementLineItem]
    validation_passed: bool


class IssueRecord(StrictBase):
    """Row contract for output/issues.json."""

    issue_id: str
    file_name: str
    line_number: Optional[int]
    entity_id: Optional[str]
    category: Literal[
        "MISSING_FX_RATE",
        "COA_MAPPING_ERROR",
        "SUBLEDGER_VARIANCE",
        "INTERCOMPANY_DIFFERENCE",
        "NON_COTERMINOUS_PERIOD",
        "INVALID_JOURNAL",
        "DUPLICATE_JOURNAL",
        "PROMPT_INJECTION",
    ]
    disposition: Literal["blocked", "assumed", "flagged"]
    amount_affected: Optional[Decimal]
    currency: Optional[str]
    description: str
    action_taken: str
    downstream_impact: list[str]


class JournalDecisionRecord(StrictBase):
    """Audit decision for each manual journal entry in adjustments.json."""

    journal_id: str
    line_number: int
    entity_id: str
    status: Literal["posted", "rejected", "held_for_review"]
    reasons: list[str]
    lineage: SourceLineage


class JournalsControlSummary(StrictBase):
    posted: int = Field(ge=0)
    rejected: int = Field(ge=0)
    held_for_review: int = Field(ge=0)


class ControlFigureValue(StrictBase):
    value: Optional[Any]
    null_reason: Optional[str] = None
    source_lineage: list[SourceLineage] = Field(default_factory=list)


class ControlFiguresOutput(StrictBase):
    """Exact 12-key contract for output/control_figures_<initials>.json."""

    group_revenue: ControlFigureValue
    group_profit: ControlFigureValue
    profit_owners: ControlFigureValue
    profit_nci: ControlFigureValue
    nci_closing: ControlFigureValue
    goodwill_closing: ControlFigureValue
    translation_reserve_movement: ControlFigureValue
    total_assets: ControlFigureValue
    total_equity: ControlFigureValue
    intercompany_difference: ControlFigureValue
    sgd_bank_gbp: ControlFigureValue
    journals: ControlFigureValue
