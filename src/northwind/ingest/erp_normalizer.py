import csv
from decimal import Decimal
from pathlib import Path

from northwind.contracts.inputs import EntityMaster, NormalizedTbLine
from northwind.contracts.lineage import SourceLineage


def _parse_decimal(raw: str) -> Decimal:
    cleaned = raw.strip().replace(",", "")
    if not cleaned:
        raise ValueError("Empty numeric field encountered during ERP ingestion.")
    return Decimal(cleaned)


def normalize_trial_balance(tb_path: Path, entity: EntityMaster) -> list[NormalizedTbLine]:
    """
    Parse an entity trial balance CSV into canonical signed Decimal rows (Dr > 0, Cr < 0).
    Preserves exact 1-based physical line numbers (header = line 1, first data row = line 2)
    and never merges distinct rows that share a nominal code (e.g., UK cost-centre rows).
    """
    rows: list[NormalizedTbLine] = []
    with tb_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        try:
            headers = [h.strip() for h in next(reader)]
        except StopIteration as exc:
            raise ValueError(f"Trial balance file {tb_path.name} is empty.") from exc

        for line_num, raw_values in enumerate(reader, start=2):
            if not any(cell.strip() for cell in raw_values):
                continue
            record = dict(zip(headers, [v.strip() for v in raw_values]))

            if entity.erp_system == "NetSuite":
                local_code = record["account_code"]
                local_name = record["account_name"]
                debit = _parse_decimal(record["debit"])
                credit = _parse_decimal(record["credit"])
                signed_amount = debit - credit
                cost_centre = None
                period = "FY2024"
                txn_currency = entity.functional_currency
                txn_amount = signed_amount

            elif entity.erp_system == "Sage 50":
                local_code = record["nominal_code"]
                local_name = record["description"]
                cost_centre = record["cost_centre"] or None
                period = "FY2024"
                signed_amount = _parse_decimal(record["balance"])
                txn_currency = record["txn_currency"] or entity.functional_currency
                txn_amount = (
                    _parse_decimal(record["txn_amount"])
                    if record["txn_amount"]
                    else signed_amount
                )

            elif entity.erp_system == "Tally Prime":
                local_code = record["ledger_code"]
                local_name = record["ledger_name"]
                cost_centre = None
                period = record["period"] or None
                raw_amt = _parse_decimal(record["amount"])
                dr_cr = record["dr_cr"]
                if dr_cr not in ("Dr", "Cr"):
                    raise ValueError(
                        f"Invalid dr_cr '{dr_cr}' in {tb_path.name} line {line_num}."
                    )
                signed_amount = raw_amt if dr_cr == "Dr" else -raw_amt
                txn_currency = entity.functional_currency
                txn_amount = signed_amount

            else:
                raise ValueError(f"Unsupported ERP system: {entity.erp_system}")

            lineage = SourceLineage(
                file_name=tb_path.name,
                line_number=line_num,
                entity_id=entity.entity_id,
                source_code=local_code,
                source_currency=txn_currency,
                source_amount=(
                    txn_amount if txn_currency != entity.functional_currency else signed_amount
                ),
                transformation_step="ERP_INGEST",
            )
            rows.append(
                NormalizedTbLine(
                    entity_id=entity.entity_id,
                    erp_system=entity.erp_system,
                    local_code=local_code,
                    local_name=local_name,
                    cost_centre=cost_centre,
                    period=period,
                    functional_currency=entity.functional_currency,
                    signed_amount=signed_amount,
                    txn_currency=txn_currency,
                    txn_amount=txn_amount,
                    lineage=lineage,
                )
            )
    return rows
