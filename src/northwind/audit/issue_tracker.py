from decimal import Decimal
from typing import Literal, Optional

from northwind.contracts.outputs import IssueRecord


class IssueTracker:
    """Deterministic registry of every defect, override, block, and warning found."""

    def __init__(self) -> None:
        self._records: list[IssueRecord] = []

    def add(
        self,
        *,
        file_name: str,
        line_number: Optional[int],
        entity_id: Optional[str],
        category: Literal[
            "MISSING_FX_RATE",
            "COA_MAPPING_ERROR",
            "SUBLEDGER_VARIANCE",
            "INTERCOMPANY_DIFFERENCE",
            "NON_COTERMINOUS_PERIOD",
            "INVALID_JOURNAL",
            "DUPLICATE_JOURNAL",
            "PROMPT_INJECTION",
        ],
        disposition: Literal["blocked", "assumed", "flagged"],
        amount_affected: Optional[Decimal],
        currency: Optional[str],
        description: str,
        action_taken: str,
        downstream_impact: list[str],
    ) -> IssueRecord:
        issue_id = f"ISS-{len(self._records) + 1:03d}"
        record = IssueRecord(
            issue_id=issue_id,
            file_name=file_name,
            line_number=line_number,
            entity_id=entity_id,
            category=category,
            disposition=disposition,
            amount_affected=amount_affected,
            currency=currency,
            description=description,
            action_taken=action_taken,
            downstream_impact=downstream_impact,
        )
        self._records.append(record)
        return record

    @property
    def records(self) -> list[IssueRecord]:
        return list(self._records)
