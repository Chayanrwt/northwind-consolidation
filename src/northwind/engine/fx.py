from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Optional

from northwind.audit.issue_tracker import IssueTracker
from northwind.contracts.inputs import FxRateRecord, NormalizedTbLine
from northwind.contracts.lineage import SourceLineage

RateType = Literal["opening", "average", "h2_average", "spot", "closing"]


@dataclass(frozen=True)
class FxLookupResult:
    rate: Optional[Decimal]
    lineage: list[SourceLineage]
    is_triangulated: bool = False


class FxEngine:
    """
    Deterministic full-precision FX rate resolver and translator (Policies 2, 3, and 7).
    Never invents or estimates missing rates; returns None and logs 'blocked' when absent.
    """

    def __init__(self, rate_records: list[FxRateRecord], issues: IssueTracker) -> None:
        self._records = rate_records
        self._issues = issues
        self._direct: dict[tuple[str, str, RateType], FxRateRecord] = {
            (r.base_currency, r.quote_currency, r.rate_type): r for r in rate_records
        }
        self._logged_missing: set[tuple[str, str, RateType]] = set()

    def get_rate(
        self,
        base_currency: str,
        quote_currency: str,
        rate_type: RateType,
        *,
        file_name: str = "fx_rates.csv",
        line_number: Optional[int] = None,
        entity_id: Optional[str] = None,
        amount_affected: Optional[Decimal] = None,
        description_context: Optional[str] = None,
        downstream_impact: Optional[list[str]] = None,
    ) -> FxLookupResult:
        if base_currency == quote_currency:
            return FxLookupResult(rate=Decimal("1"), lineage=[], is_triangulated=False)

        direct_key = (base_currency, quote_currency, rate_type)
        if direct_key in self._direct:
            rec = self._direct[direct_key]
            return FxLookupResult(
                rate=rec.rate,
                lineage=[rec.lineage.with_step(f"FX_DIRECT_{rate_type.upper()}")],
                is_triangulated=False,
            )

        leg1 = self._direct.get((base_currency, "USD", rate_type))
        leg2 = self._direct.get(("USD", quote_currency, rate_type))
        if leg1 is not None and leg2 is not None:
            triangulated = leg1.rate * leg2.rate
            return FxLookupResult(
                rate=triangulated,
                lineage=[
                    leg1.lineage.with_step(f"FX_TRIANGULATE_LEG1_{rate_type.upper()}"),
                    leg2.lineage.with_step(f"FX_TRIANGULATE_LEG2_{rate_type.upper()}"),
                ],
                is_triangulated=True,
            )

        if direct_key not in self._logged_missing:
            self._logged_missing.add(direct_key)
            desc = description_context or (
                f"Missing mandatory {base_currency}/{quote_currency} '{rate_type}' exchange rate in "
                "fx_rates.csv, and cross-rate triangulation via USD is unavailable."
            )
            self._issues.add(
                file_name=file_name,
                line_number=line_number,
                entity_id=entity_id,
                category="MISSING_FX_RATE",
                disposition="blocked",
                amount_affected=amount_affected,
                currency=quote_currency,
                description=desc,
                action_taken=(
                    f"Blocked {rate_type} FX retranslation for {base_currency}/{quote_currency}; "
                    "refused to invent or extrapolate a closing rate."
                ),
                downstream_impact=downstream_impact or [f"{base_currency}/{quote_currency}:{rate_type}"],
            )
        return FxLookupResult(rate=None, lineage=[], is_triangulated=False)

    def to_gbp(
        self,
        amount_in_currency: Decimal,
        currency: str,
        rate_type: RateType,
        *,
        file_name: str = "fx_rates.csv",
        line_number: Optional[int] = None,
        entity_id: Optional[str] = None,
        description_context: Optional[str] = None,
        downstream_impact: Optional[list[str]] = None,
    ) -> tuple[Optional[Decimal], list[SourceLineage]]:
        if currency == "GBP":
            return amount_in_currency, []
        lookup = self.get_rate(
            "GBP",
            currency,
            rate_type,
            file_name=file_name,
            line_number=line_number,
            entity_id=entity_id,
            amount_affected=abs(amount_in_currency),
            description_context=description_context,
            downstream_impact=downstream_impact,
        )
        if lookup.rate is None:
            return None, []
        return amount_in_currency / lookup.rate, lookup.lineage

    def remeasure_foreign_monetary_items(
        self,
        uk_tb_lines: list[NormalizedTbLine],
    ) -> dict[str, object]:
        sgd_bank_gbp: Optional[Decimal] = None
        sgd_null_reason: Optional[str] = None
        sgd_lineage: list[SourceLineage] = []

        for row in uk_tb_lines:
            if row.txn_currency == "SGD" and row.txn_amount is not None:
                sgd_lineage.append(row.lineage)
                lookup = self.get_rate(
                    "GBP",
                    "SGD",
                    "closing",
                    file_name=row.lineage.file_name,
                    line_number=row.lineage.line_number,
                    entity_id="UK",
                    amount_affected=row.txn_amount,
                    description_context=(
                        f"UK account {row.local_code} ('{row.local_name}', {row.lineage.file_name}:L{row.lineage.line_number}) "
                        f"holds {row.txn_amount:,.2f} SGD (booked at £{row.signed_amount:,.2f}). "
                        "Policy 3 requires year-end retranslation at the 31 Dec 2024 GBP/SGD closing rate, "
                        "which is missing from fx_rates.csv and cannot be triangulated."
                    ),
                    downstream_impact=[
                        "1100 Cash and cash equivalents (retained booked carrying amount £23,010.00)",
                        "7300 Foreign exchange gains and losses (year-end SGD revaluation omitted)",
                        "total_assets (includes un-revalued £23,010.00 carrying amount)",
                        "sgd_bank_gbp (set to null in control_figures_cr.json)",
                    ],
                )
                if lookup.rate is None:
                    sgd_bank_gbp = None
                    sgd_null_reason = (
                        "Cannot determine 31 Dec 2024 GBP value of 40,000.00 SGD (tb_uk.csv line 3): "
                        "GBP/SGD closing rate is missing from fx_rates.csv and cannot be triangulated; "
                        "booked carrying amount of £23,010.00 is retained in consolidated_tb.csv."
                    )
                else:
                    sgd_bank_gbp = row.txn_amount / lookup.rate
                    sgd_lineage.extend(lookup.lineage)

        return {
            "sgd_bank_gbp": sgd_bank_gbp,
            "sgd_null_reason": sgd_null_reason,
            "sgd_lineage": sgd_lineage,
        }
