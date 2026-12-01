from decimal import Decimal

from northwind.audit.issue_tracker import IssueTracker
from northwind.contracts.inputs import NormalizedTbLine, SubledgerControlRecord


def validate_subledger_controls(
    trial_balances: dict[str, list[NormalizedTbLine]],
    resolved_mappings: dict[str, dict[str, str]],
    subledger_controls: list[SubledgerControlRecord],
    issues: IssueTracker,
) -> list[dict[str, object]]:
    """
    Compare entity GL trade receivables (group 1200) and trade payables (group 2100)
    against subledger_controls.csv in each entity's functional currency.
    Never invents plug entries; logs discrepancies as 'flagged'.
    """
    gl_totals: dict[tuple[str, str], Decimal] = {}
    gl_line_refs: dict[tuple[str, str], int] = {}

    for ent_id, rows in trial_balances.items():
        ent_map = resolved_mappings[ent_id]
        for row in rows:
            grp = ent_map[row.local_code]
            if grp in ("1200", "2100"):
                gl_totals[(ent_id, grp)] = (
                    gl_totals.get((ent_id, grp), Decimal("0.00")) + row.signed_amount
                )
                gl_line_refs.setdefault((ent_id, grp), row.lineage.line_number)

    breaks: list[dict[str, object]] = []
    for ctrl in subledger_controls:
        ledger_lower = ctrl.ledger.lower()
        if "receivable" in ledger_lower:
            grp_code = "1200"
            gl_abs = gl_totals.get((ctrl.entity_id, grp_code), Decimal("0.00"))
        elif "payable" in ledger_lower:
            grp_code = "2100"
            gl_abs = -gl_totals.get((ctrl.entity_id, grp_code), Decimal("0.00"))
        else:
            continue

        variance = gl_abs - ctrl.control_total
        if variance != Decimal("0.00"):
            tb_file = f"tb_{ctrl.entity_id.lower()}.csv"
            tb_line = gl_line_refs.get((ctrl.entity_id, grp_code))
            issues.add(
                file_name=ctrl.lineage.file_name,
                line_number=ctrl.lineage.line_number,
                entity_id=ctrl.entity_id,
                category="SUBLEDGER_VARIANCE",
                disposition="flagged",
                amount_affected=abs(variance),
                currency=ctrl.currency,
                description=(
                    f"{ctrl.entity_id} {ctrl.ledger} GL balance ({gl_abs:,.2f} {ctrl.currency}, "
                    f"{tb_file}:L{tb_line}) exceeds subledger control total "
                    f"({ctrl.control_total:,.2f} {ctrl.currency}) by {variance:,.2f} {ctrl.currency}."
                ),
                action_taken=(
                    "Preserved balanced GL control account balance without fabricating a plug entry; "
                    "flagged variance for subledger reconciliation."
                ),
                downstream_impact=[
                    f"{grp_code} ({'Trade receivables' if grp_code == '1200' else 'Trade payables'})",
                    "total_assets" if grp_code == "1200" else "total_liabilities",
                ],
            )
            breaks.append(
                {
                    "entity_id": ctrl.entity_id,
                    "group_account": grp_code,
                    "gl_balance": gl_abs,
                    "subledger_total": ctrl.control_total,
                    "variance": variance,
                    "currency": ctrl.currency,
                }
            )
    return breaks
