"""Strict Pydantic v2 data contracts for inputs, lineage, and consolidation outputs."""

from northwind.contracts.inputs import (
    CoaMappingRule,
    CoaOverrideRule,
    EntityMaster,
    FxRateRecord,
    GroupCoaAccount,
    IndiaMonthlyPlRecord,
    IntercompanyRecord,
    ManualJournalEntry,
    ManualJournalLine,
    NormalizedTbLine,
    PriorYearEquityRecord,
    SubledgerControlRecord,
)
from northwind.contracts.lineage import SourceLineage
from northwind.contracts.outputs import (
    ConsolidatedTBRow,
    ControlFiguresOutput,
    ControlFigureValue,
    EliminationRow,
    FinancialStatementOutput,
    IssueRecord,
    JournalDecisionRecord,
    JournalsControlSummary,
    StatementLineItem,
)

__all__ = [
    "SourceLineage",
    "EntityMaster",
    "GroupCoaAccount",
    "CoaMappingRule",
    "CoaOverrideRule",
    "FxRateRecord",
    "PriorYearEquityRecord",
    "SubledgerControlRecord",
    "IntercompanyRecord",
    "IndiaMonthlyPlRecord",
    "NormalizedTbLine",
    "ManualJournalLine",
    "ManualJournalEntry",
    "ConsolidatedTBRow",
    "EliminationRow",
    "StatementLineItem",
    "FinancialStatementOutput",
    "IssueRecord",
    "JournalDecisionRecord",
    "JournalsControlSummary",
    "ControlFigureValue",
    "ControlFiguresOutput",
]
