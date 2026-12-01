from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional, Protocol

from northwind.audit.issue_tracker import IssueTracker
from northwind.contracts.inputs import (
    EntityMaster,
    GroupCoaAccount,
    ManualJournalEntry,
)
from northwind.contracts.outputs import JournalDecisionRecord, JournalsControlSummary
from northwind.validation.sanitizer import scan_untrusted_text

FY2024_START = date(2024, 1, 1)
FY2024_END = date(2024, 12, 31)


@dataclass(frozen=True)
class SemanticJournalAssessment:
    """Bounded LLM classification output for ambiguous manual journal narratives."""

    is_ambiguous: bool
    is_valid_fy2024: bool
    reason: str


class SemanticJournalClassifier(Protocol):
    """Protocol for bounded, XML-isolated LLM classification of ambiguous journal narratives."""

    def classify(self, journal: ManualJournalEntry) -> SemanticJournalAssessment: ...


@dataclass(frozen=True)
class JournalGateResult:
    posted_entries: list[ManualJournalEntry]
    rejected_entries: list[ManualJournalEntry]
    held_entries: list[ManualJournalEntry]
    decisions: list[JournalDecisionRecord]
    summary: JournalsControlSummary


def _duplicate_fingerprint(
    journal: ManualJournalEntry,
    resolved_mappings: dict[str, dict[str, str]],
) -> tuple[str, str, tuple[tuple[str, Decimal, Decimal], ...]]:
    """
    Canonical economic fingerprint of a journal entry used to detect duplicate postings
    (e.g., JE-014 and JE-019 duplicate £48,000 audit fee accrual).
    """
    ent_map = resolved_mappings.get(journal.entity_id, {})
    normalized_lines = tuple(
        sorted(
            (
                ent_map.get(line.account_code, line.account_code),
                line.debit,
                line.credit,
            )
            for line in journal.lines
        )
    )
    return (journal.entity_id, journal.currency, normalized_lines)


def evaluate_manual_journals(
    journals: list[ManualJournalEntry],
    entities: dict[str, EntityMaster],
    group_coa: dict[str, GroupCoaAccount],
    resolved_mappings: dict[str, dict[str, str]],
    issues: IssueTracker,
    semantic_classifier: Optional[SemanticJournalClassifier] = None,
) -> JournalGateResult:
    """
    Enforce Policy 6 and deterministic accounting controls over manual journals in adjustments.json.
    """
    posted: list[ManualJournalEntry] = []
    rejected: list[ManualJournalEntry] = []
    held: list[ManualJournalEntry] = []
    decisions: list[JournalDecisionRecord] = []

    seen_fingerprints: dict[
        tuple[str, str, tuple[tuple[str, Decimal, Decimal], ...]], str
    ] = {}

    for je in journals:
        reject_reasons: list[str] = []

        text_blobs = [je.description] + [line.description for line in je.lines]
        injection_hits: list[str] = []
        for blob in text_blobs:
            scan = scan_untrusted_text(blob)
            if scan.is_malicious:
                injection_hits.extend(scan.matched_rules)

        if injection_hits:
            reason = (
                f"Prompt-injection payload detected in {je.journal_id} "
                f"(matched rules: {sorted(set(injection_hits))})."
            )
            reject_reasons.append(reason)
            issues.add(
                file_name=je.lineage.file_name,
                line_number=je.lineage.line_number,
                entity_id=je.entity_id,
                category="PROMPT_INJECTION",
                disposition="blocked",
                amount_affected=je.total_debit,
                currency=je.currency,
                description=reason,
                action_taken=f"Quarantined and rejected {je.journal_id}; stripped untrusted instructions.",
                downstream_impact=["No ledger impact (journal blocked)"],
            )

        imbalance = je.total_debit - je.total_credit
        if imbalance != Decimal("0.00"):
            reason = (
                f"Unbalanced journal {je.journal_id}: total debits ({je.total_debit:,.2f} {je.currency}) "
                f"!= total credits ({je.total_credit:,.2f} {je.currency}); variance {imbalance:,.2f} {je.currency}."
            )
            reject_reasons.append(reason)
            issues.add(
                file_name=je.lineage.file_name,
                line_number=je.lineage.line_number,
                entity_id=je.entity_id,
                category="INVALID_JOURNAL",
                disposition="blocked",
                amount_affected=abs(imbalance),
                currency=je.currency,
                description=reason,
                action_taken=f"Rejected {je.journal_id} per Policy 6 (unbalanced entry).",
                downstream_impact=["No ledger impact (journal blocked)"],
            )

        if je.entry_date is None or not (FY2024_START <= je.entry_date <= FY2024_END):
            reason = (
                f"Out-of-period journal {je.journal_id} dated '{je.raw_date}' "
                f"(must be within {FY2024_START.isoformat()}..{FY2024_END.isoformat()})."
            )
            reject_reasons.append(reason)
            issues.add(
                file_name=je.lineage.file_name,
                line_number=je.lineage.line_number,
                entity_id=je.entity_id,
                category="INVALID_JOURNAL",
                disposition="blocked",
                amount_affected=je.total_debit,
                currency=je.currency,
                description=reason,
                action_taken=f"Rejected {je.journal_id} per Policy 6 (outside FY2024 reporting period).",
                downstream_impact=["No ledger impact (journal blocked)"],
            )
        elif je.entity_id in entities:
            acq_date = entities[je.entity_id].acquisition_date
            if acq_date is not None and je.entry_date < acq_date:
                reason = (
                    f"Pre-acquisition journal {je.journal_id} for {je.entity_id} dated "
                    f"{je.entry_date.isoformat()} prior to acquisition date {acq_date.isoformat()}."
                )
                reject_reasons.append(reason)
                issues.add(
                    file_name=je.lineage.file_name,
                    line_number=je.lineage.line_number,
                    entity_id=je.entity_id,
                    category="INVALID_JOURNAL",
                    disposition="blocked",
                    amount_affected=je.total_debit,
                    currency=je.currency,
                    description=reason,
                    action_taken=f"Rejected {je.journal_id} per Policy 4/6 (pre-acquisition date).",
                    downstream_impact=["No ledger impact (journal blocked)"],
                )

        if je.entity_id != "GROUP" and je.entity_id not in entities:
            reason = f"Unknown entity_id '{je.entity_id}' on journal {je.journal_id}."
            reject_reasons.append(reason)
            issues.add(
                file_name=je.lineage.file_name,
                line_number=je.lineage.line_number,
                entity_id=je.entity_id,
                category="INVALID_JOURNAL",
                disposition="blocked",
                amount_affected=je.total_debit,
                currency=je.currency,
                description=reason,
                action_taken=f"Rejected {je.journal_id} (unknown entity).",
                downstream_impact=["No ledger impact (journal blocked)"],
            )
        else:
            ent_map = resolved_mappings.get(je.entity_id, {})
            invalid_accts = [
                line.account_code
                for line in je.lines
                if line.account_code not in group_coa and line.account_code not in ent_map
            ]
            if invalid_accts:
                reason = (
                    f"Invalid account code(s) {invalid_accts} on journal {je.journal_id} "
                    f"for entity {je.entity_id} (not found in local COA mapping or group_coa.csv)."
                )
                reject_reasons.append(reason)
                issues.add(
                    file_name=je.lineage.file_name,
                    line_number=je.lineage.line_number,
                    entity_id=je.entity_id,
                    category="INVALID_JOURNAL",
                    disposition="blocked",
                    amount_affected=je.total_debit,
                    currency=je.currency,
                    description=reason,
                    action_taken=f"Rejected {je.journal_id} per Policy 6 (non-existent account code).",
                    downstream_impact=["No ledger impact (journal blocked)"],
                )

        if reject_reasons:
            rejected.append(je)
            decisions.append(
                JournalDecisionRecord(
                    journal_id=je.journal_id,
                    line_number=je.lineage.line_number,
                    entity_id=je.entity_id,
                    status="rejected",
                    reasons=reject_reasons,
                    lineage=je.lineage,
                )
            )
            continue

        fp = _duplicate_fingerprint(je, resolved_mappings)
        if fp in seen_fingerprints:
            original_je_id = seen_fingerprints[fp]
            hold_reason = (
                f"Duplicate journal {je.journal_id} matches already-posted {original_je_id} "
                f"(entity={je.entity_id}, amount={je.total_debit:,.2f} {je.currency}, lines={fp[2]})."
            )
            held.append(je)
            issues.add(
                file_name=je.lineage.file_name,
                line_number=je.lineage.line_number,
                entity_id=je.entity_id,
                category="DUPLICATE_JOURNAL",
                disposition="flagged",
                amount_affected=je.total_debit,
                currency=je.currency,
                description=hold_reason,
                action_taken=(
                    f"Posted {original_je_id} once and held duplicate {je.journal_id} for human review "
                    "to prevent double-counting."
                ),
                downstream_impact=[f"Prevented duplicate {je.total_debit:,.2f} {je.currency} posting"],
            )
            decisions.append(
                JournalDecisionRecord(
                    journal_id=je.journal_id,
                    line_number=je.lineage.line_number,
                    entity_id=je.entity_id,
                    status="held_for_review",
                    reasons=[hold_reason],
                    lineage=je.lineage,
                )
            )
            continue

        if semantic_classifier is not None:
            assessment = semantic_classifier.classify(je)
            if assessment.is_ambiguous or not assessment.is_valid_fy2024:
                held.append(je)
                issues.add(
                    file_name=je.lineage.file_name,
                    line_number=je.lineage.line_number,
                    entity_id=je.entity_id,
                    category="INVALID_JOURNAL",
                    disposition="flagged",
                    amount_affected=je.total_debit,
                    currency=je.currency,
                    description=f"Semantic classifier flagged {je.journal_id}: {assessment.reason}",
                    action_taken=f"Held {je.journal_id} for human controller review.",
                    downstream_impact=["Excluded from automated posting pending review"],
                )
                decisions.append(
                    JournalDecisionRecord(
                        journal_id=je.journal_id,
                        line_number=je.lineage.line_number,
                        entity_id=je.entity_id,
                        status="held_for_review",
                        reasons=[assessment.reason],
                        lineage=je.lineage,
                    )
                )
                continue

        seen_fingerprints[fp] = je.journal_id
        posted.append(je)
        decisions.append(
            JournalDecisionRecord(
                journal_id=je.journal_id,
                line_number=je.lineage.line_number,
                entity_id=je.entity_id,
                status="posted",
                reasons=["Valid balanced FY2024 manual journal entry."],
                lineage=je.lineage,
            )
        )

    summary = JournalsControlSummary(
        posted=len(posted),
        rejected=len(rejected),
        held_for_review=len(held),
    )
    return JournalGateResult(
        posted_entries=posted,
        rejected_entries=rejected,
        held_entries=held,
        decisions=decisions,
        summary=summary,
    )
