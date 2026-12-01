from datetime import date
from decimal import Decimal
from typing import Literal, Optional
from pydantic import Field, model_validator

from northwind.contracts.lineage import SourceLineage, StrictBase


class EntityMaster(StrictBase):
    entity_id: Literal["US", "UK", "IN"]
    legal_name: str
    country: str
    functional_currency: Literal["USD", "GBP", "INR"]
    ownership_pct: Decimal = Field(ge=Decimal("0"), le=Decimal("100"))
    acquisition_date: Optional[date] = None
    financial_year_end: str
    erp_system: str
    tb_file: str
    lineage: SourceLineage


class GroupCoaAccount(StrictBase):
    account_code: str
    account_name: str
    account_type: Literal["Asset", "Liability", "Equity", "Revenue", "Expense"]
    statement: Literal["BS", "PL"]
    cash_flow_category: Literal["Cash", "Operating", "Investing", "Financing", "NonCash"]
    normal_balance: Literal["Debit", "Credit"]
    lineage: SourceLineage


class CoaMappingRule(StrictBase):
    entity_id: Literal["UK", "IN"]
    local_code: str
    local_name: str
    group_code: str
    lineage: SourceLineage


class CoaOverrideRule(StrictBase):
    """Explicit, configurable rule overriding a defective local-to-group COA mapping."""

    rule_id: str
    entity_id: Literal["US", "UK", "IN"]
    local_code: str
    expected_local_name: str
    bad_group_code: str
    corrected_group_code: str
    rationale: str


class FxRateRecord(StrictBase):
    base_currency: str
    quote_currency: str
    rate_type: Literal["opening", "average", "h2_average", "spot", "closing"]
    rate: Decimal = Field(gt=Decimal("0"))
    as_of: str
    convention: str
    lineage: SourceLineage


class PriorYearEquityRecord(StrictBase):
    group_account: str
    account_name: str
    amount_gbp: Decimal
    as_of: date
    note: str = ""
    lineage: SourceLineage


class SubledgerControlRecord(StrictBase):
    entity_id: Literal["US", "UK", "IN"]
    ledger: str
    currency: Literal["USD", "GBP", "INR"]
    control_total: Decimal
    as_of: date
    lineage: SourceLineage


class IntercompanyRecord(StrictBase):
    reporting_entity: Literal["US", "UK", "IN"]
    counterparty: Literal["US", "UK", "IN"]
    doc_ref: str
    doc_date: date
    doc_currency: str
    doc_amount: Decimal
    booked_currency: str
    booked_amount: Decimal
    description: str
    lineage: SourceLineage


class IndiaMonthlyPlRecord(StrictBase):
    ledger_code: str
    ledger_name: str
    month: str  # YYYY-MM
    amount: Decimal = Field(ge=Decimal("0"))
    dr_cr: Literal["Dr", "Cr"]
    signed_amount: Decimal  # Dr > 0, Cr < 0
    lineage: SourceLineage


class NormalizedTbLine(StrictBase):
    """Canonical ERP-agnostic trial balance line (Dr > 0, Cr < 0 in functional currency)."""

    entity_id: Literal["US", "UK", "IN"]
    erp_system: str
    local_code: str
    local_name: str
    cost_centre: Optional[str] = None
    period: Optional[str] = None
    functional_currency: Literal["USD", "GBP", "INR"]
    signed_amount: Decimal
    txn_currency: str
    txn_amount: Optional[Decimal] = None
    lineage: SourceLineage


class ManualJournalLine(StrictBase):
    line_index: int = Field(ge=1)
    account_code: str
    account_name: Optional[str] = None
    debit: Decimal = Field(default=Decimal("0.00"))
    credit: Decimal = Field(default=Decimal("0.00"))
    description: str = ""

    @property
    def signed_amount(self) -> Decimal:
        """Signed ledger impact (Dr > 0, Cr < 0)."""
        return self.debit - self.credit


class ManualJournalEntry(StrictBase):
    journal_id: str
    entity_id: str
    entry_date: Optional[date] = None
    raw_date: str
    currency: str
    description: str
    prepared_by: Optional[str] = None
    lines: list[ManualJournalLine] = Field(min_length=1)
    lineage: SourceLineage

    @property
    def total_debit(self) -> Decimal:
        return sum((line.debit for line in self.lines), Decimal("0.00"))

    @property
    def total_credit(self) -> Decimal:
        return sum((line.credit for line in self.lines), Decimal("0.00"))

    @model_validator(mode="after")
    def validate_lines_present(self) -> "ManualJournalEntry":
        if not self.lines:
            raise ValueError("ManualJournalEntry must contain at least one line.")
        return self
