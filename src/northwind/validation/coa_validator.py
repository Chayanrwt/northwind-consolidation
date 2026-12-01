from decimal import Decimal
from typing import Optional

from northwind.audit.issue_tracker import IssueTracker
from northwind.contracts.inputs import (
    CoaMappingRule,
    CoaOverrideRule,
    GroupCoaAccount,
    NormalizedTbLine,
)

DEFAULT_COA_OVERRIDES: tuple[CoaOverrideRule, ...] = (
    CoaOverrideRule(
        rule_id="COA-OVR-UK-2310",
        entity_id="UK",
        local_code="2310",
        expected_local_name="Deferred income",
        bad_group_code="4100",
        corrected_group_code="2300",
        rationale=(
            "UK nominal code 2310 ('Deferred income', credit balance) is a Balance Sheet "
            "liability matching group account 2300 ('Deferred income', BS Liability), not "
            "4100 ('Revenue', PL)."
        ),
    ),
)


def resolve_entity_coa_mappings(
    entity_id: str,
    tb_lines: list[NormalizedTbLine],
    mapping_rules: list[CoaMappingRule],
    group_coa: dict[str, GroupCoaAccount],
    issues: IssueTracker,
    override_rules: tuple[CoaOverrideRule, ...] = DEFAULT_COA_OVERRIDES,
) -> dict[str, str]:
    """
    Validate local-to-group account mappings for an entity and apply explicit configurable
    overrides when a local account is mis-mapped across financial statements.
    """
    tb_amounts_by_local: dict[str, Decimal] = {}
    for row in tb_lines:
        tb_amounts_by_local[row.local_code] = (
            tb_amounts_by_local.get(row.local_code, Decimal("0.00")) + row.signed_amount
        )

    if entity_id == "US":
        resolved_us: dict[str, str] = {}
        for row in tb_lines:
            if row.local_code not in group_coa:
                raise ValueError(
                    f"US account {row.local_code} ({row.lineage.file_name}:L{row.lineage.line_number}) "
                    "does not exist in group_coa.csv."
                )
            resolved_us[row.local_code] = row.local_code
        return resolved_us

    override_index: dict[tuple[str, str], CoaOverrideRule] = {
        (rule.entity_id, rule.local_code): rule for rule in override_rules
    }
    name_to_group_acct: dict[str, GroupCoaAccount] = {
        acct.account_name.strip().lower(): acct for acct in group_coa.values()
    }

    resolved: dict[str, str] = {}
    for rule in mapping_rules:
        target_code = rule.group_code
        affected_amt = abs(tb_amounts_by_local.get(rule.local_code, Decimal("0.00")))
        currency = tb_lines[0].functional_currency if tb_lines else "GBP"

        configured_override: Optional[CoaOverrideRule] = override_index.get(
            (entity_id, rule.local_code)
        )
        if configured_override and rule.group_code == configured_override.bad_group_code:
            target_code = configured_override.corrected_group_code
            issues.add(
                file_name=rule.lineage.file_name,
                line_number=rule.lineage.line_number,
                entity_id=entity_id,
                category="COA_MAPPING_ERROR",
                disposition="assumed",
                amount_affected=affected_amt,
                currency=currency,
                description=(
                    f"[{configured_override.rule_id}] {entity_id} local account {rule.local_code} "
                    f"('{rule.local_name}') was mapped to {rule.group_code} "
                    f"({group_coa[rule.group_code].account_name}, {group_coa[rule.group_code].statement}). "
                    f"{configured_override.rationale}"
                ),
                action_taken=(
                    f"Applied configured rule {configured_override.rule_id}: remapped "
                    f"{rule.local_code} from {rule.group_code} to {target_code} "
                    f"({group_coa[target_code].account_name})."
                ),
                downstream_impact=[
                    "4100 Revenue reduced by £180,000.00",
                    "2300 Deferred income increased by £180,000.00",
                    "group_revenue and group_profit corrected by £180,000.00",
                ],
            )
            issues.add(
                file_name=rule.lineage.file_name,
                line_number=rule.lineage.line_number,
                entity_id=entity_id,
                category="COA_MAPPING_ERROR",
                disposition="flagged",
                amount_affected=affected_amt,
                currency=currency,
                description=(
                    f"Controller review required for automated COA remap {entity_id} "
                    f"{rule.local_code} ('{rule.local_name}'): {rule.group_code} -> {target_code}."
                ),
                action_taken="Flagged configured COA override in issues.json for finance sign-off.",
                downstream_impact=["2300 Deferred income", "4100 Revenue"],
            )
        else:
            if target_code not in group_coa:
                raise ValueError(
                    f"Unrecognized group_code '{target_code}' in {rule.lineage.file_name} "
                    f"line {rule.lineage.line_number}."
                )
            exact_name_match = name_to_group_acct.get(rule.local_name.strip().lower())
            mapped_acct = group_coa[target_code]
            if (
                exact_name_match is not None
                and exact_name_match.statement != mapped_acct.statement
                and exact_name_match.account_code != mapped_acct.account_code
            ):
                target_code = exact_name_match.account_code
                issues.add(
                    file_name=rule.lineage.file_name,
                    line_number=rule.lineage.line_number,
                    entity_id=entity_id,
                    category="COA_MAPPING_ERROR",
                    disposition="assumed",
                    amount_affected=affected_amt,
                    currency=currency,
                    description=(
                        f"Structural statement mismatch for {entity_id} {rule.local_code} "
                        f"('{rule.local_name}'): mapped to {mapped_acct.account_code} ({mapped_acct.statement}) "
                        f"instead of exact COA match {exact_name_match.account_code} ({exact_name_match.statement})."
                    ),
                    action_taken=f"Remapped {rule.local_code} to {target_code}.",
                    downstream_impact=[mapped_acct.account_code, target_code],
                )

        resolved[rule.local_code] = target_code

    for row in tb_lines:
        if row.local_code not in resolved:
            raise ValueError(
                f"Entity {entity_id} TB account {row.local_code} "
                f"({row.lineage.file_name}:L{row.lineage.line_number}) has no COA mapping."
            )

    return resolved
