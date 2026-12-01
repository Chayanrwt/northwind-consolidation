import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from northwind.engine.consolidator import ConsolidationOutputBundle, run_consolidation
from northwind.engine.statements import build_financial_statements
from northwind.ingest.loader import load_data_bundle


class _DecimalJsonEncoder(json.JSONEncoder):
    def default(self, obj: Any) -> Any:
        if isinstance(obj, Decimal):
            return float(obj)
        return super().default(obj)


def _format_lineage_column(sources: list[Any]) -> str:
    seen: set[str] = set()
    refs: list[str] = []
    for src in sources:
        ref = src.format_ref()
        if ref not in seen:
            seen.add(ref)
            refs.append(ref)
    return "; ".join(refs)


def write_outputs(
    result: ConsolidationOutputBundle,
    output_dir: Path,
    initials: str = "cr",
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    tb_path = output_dir / "consolidated_tb.csv"
    with tb_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "group_account_code",
                "group_account_name",
                "statement",
                "account_type",
                "us_gbp",
                "uk_gbp",
                "in_gbp",
                "adjustments_gbp",
                "eliminations_gbp",
                "consolidated_gbp",
                "source_rows",
            ]
        )
        for row in result.tb_rows:
            writer.writerow(
                [
                    row.group_account_code,
                    row.group_account_name,
                    row.statement,
                    row.account_type,
                    f"{row.us_gbp:.2f}",
                    f"{row.uk_gbp:.2f}",
                    f"{row.in_gbp:.2f}",
                    f"{row.adjustments_gbp:.2f}",
                    f"{row.eliminations_gbp:.2f}",
                    f"{row.consolidated_gbp:.2f}",
                    _format_lineage_column(row.source_lineage),
                ]
            )
    written.append(tb_path)

    elim_path = output_dir / "eliminations.csv"
    with elim_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "elimination_id",
                "elimination_type",
                "group_account_code",
                "group_account_name",
                "entity_id",
                "debit_gbp",
                "credit_gbp",
                "rationale",
                "eliminated_source_rows",
            ]
        )
        for row in result.eliminations:
            writer.writerow(
                [
                    row.elimination_id,
                    row.elimination_type,
                    row.group_account_code,
                    row.group_account_name,
                    row.entity_id,
                    f"{row.debit_gbp:.2f}",
                    f"{row.credit_gbp:.2f}",
                    row.rationale,
                    _format_lineage_column(row.eliminated_sources),
                ]
            )
    written.append(elim_path)

    statements = build_financial_statements(result)
    for stmt_key, stmt_model in statements.items():
        stmt_path = output_dir / f"{stmt_key}.json"
        payload = json.dumps(stmt_model.model_dump(mode="json"), indent=2, cls=_DecimalJsonEncoder)
        stmt_path.write_text(payload + "\n", encoding="utf-8", newline="\n")
        written.append(stmt_path)

    issues_path = output_dir / "issues.json"
    issues_payload = [rec.model_dump(mode="json") for rec in result.issues.records]
    issues_path.write_text(
        json.dumps(issues_payload, indent=2, cls=_DecimalJsonEncoder) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    written.append(issues_path)

    ctrl_path = output_dir / f"control_figures_{initials.lower()}.json"
    ctrl_payload = json.dumps(
        result.control_figures.model_dump(mode="json"), indent=2, cls=_DecimalJsonEncoder
    )
    ctrl_path.write_text(ctrl_payload + "\n", encoding="utf-8", newline="\n")
    written.append(ctrl_path)

    return written


def run_pipeline(
    data_dir: Path,
    output_dir: Path,
    initials: str = "cr",
) -> ConsolidationOutputBundle:
    bundle = load_data_bundle(data_dir)
    result = run_consolidation(bundle)
    write_outputs(result, output_dir, initials=initials)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Northwind Group (NWG-D0BC) Deterministic Consolidation Engine"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Path to raw input data directory (default: data)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("output"),
        help="Path to generated output directory (default: output)",
    )
    parser.add_argument(
        "--initials",
        type=str,
        default="cr",
        help="Candidate initials for control_figures_<initials>.json (default: cr)",
    )
    args = parser.parse_args()
    result = run_pipeline(args.data_dir, args.output_dir, initials=args.initials)
    print(
        f"Consolidation complete: Assets=£{result.total_assets_gbp:,.2f}, "
        f"Liabilities=£{result.total_liabilities_gbp:,.2f}, "
        f"Equity=£{result.total_equity_gbp:,.2f}, "
        f"Group Profit=£{result.group_profit_gbp:,.2f}"
    )


if __name__ == "__main__":
    main()
