import csv
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from northwind.contracts.inputs import (
    CoaMappingRule,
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
from northwind.ingest.erp_normalizer import normalize_trial_balance


@dataclass(frozen=True)
class DataBundle:
    """Immutable container of all parsed raw inputs with exact physical source lineage."""

    entities: dict[str, EntityMaster]
    group_coa: dict[str, GroupCoaAccount]
    mappings: dict[str, list[CoaMappingRule]]
    trial_balances: dict[str, list[NormalizedTbLine]]
    india_monthly_pl: list[IndiaMonthlyPlRecord]
    intercompany: list[IntercompanyRecord]
    subledger_controls: list[SubledgerControlRecord]
    fx_rates: list[FxRateRecord]
    prior_year_equity: list[PriorYearEquityRecord]
    manual_journals: list[ManualJournalEntry]


def _read_csv_rows(path: Path) -> list[tuple[int, dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        headers = [h.strip() for h in next(reader)]
        indexed: list[tuple[int, dict[str, str]]] = []
        for line_num, raw_vals in enumerate(reader, start=2):
            if not any(cell.strip() for cell in raw_vals):
                continue
            indexed.append((line_num, dict(zip(headers, [v.strip() for v in raw_vals]))))
        return indexed


def _parse_manual_journal_line(idx: int, raw: dict[str, Any]) -> ManualJournalLine:
    acct = str(
        raw.get("account_code")
        or raw.get("account")
        or raw.get("local_code")
        or raw.get("ledger_code")
        or ""
    ).strip()
    acct_name = raw.get("account_name") or raw.get("ledger_name")
    desc = str(raw.get("description") or raw.get("memo") or raw.get("narration") or "").strip()

    if "debit" in raw or "credit" in raw:
        debit = Decimal(str(raw.get("debit") or "0.00"))
        credit = Decimal(str(raw.get("credit") or "0.00"))
    elif "amount" in raw and "dr_cr" in raw:
        amt = Decimal(str(raw["amount"]))
        side = str(raw["dr_cr"]).strip().upper()
        debit = amt if side in ("DR", "DEBIT") else Decimal("0.00")
        credit = amt if side in ("CR", "CREDIT") else Decimal("0.00")
    else:
        amt = Decimal(str(raw.get("amount", "0.00")))
        debit = amt if amt > 0 else Decimal("0.00")
        credit = -amt if amt < 0 else Decimal("0.00")

    return ManualJournalLine(
        line_index=idx,
        account_code=acct,
        account_name=str(acct_name).strip() if acct_name is not None else None,
        debit=debit,
        credit=credit,
        description=desc,
    )


def _load_manual_journals(
    path: Path,
    entities: dict[str, EntityMaster],
) -> list[ManualJournalEntry]:
    raw_payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw_payload, dict):
        entries_raw = raw_payload.get("journals") or raw_payload.get("entries") or []
    elif isinstance(raw_payload, list):
        entries_raw = raw_payload
    else:
        raise ValueError(f"Unexpected JSON root type in {path.name}: {type(raw_payload)}")

    journals: list[ManualJournalEntry] = []
    for idx, item in enumerate(entries_raw, start=1):
        journal_id = str(item.get("journal_id") or item.get("id") or f"JE-ROW-{idx}").strip()
        entity_id = str(item.get("entity_id") or item.get("entity") or "GROUP").strip()
        raw_date = str(
            item.get("date") or item.get("entry_date") or item.get("posting_date") or ""
        ).strip()
        parsed_date: date | None = None
        if raw_date:
            try:
                parsed_date = date.fromisoformat(raw_date)
            except ValueError:
                parsed_date = None

        raw_currency = item.get("currency")
        if raw_currency is not None and str(raw_currency).strip():
            currency = str(raw_currency).strip()
        elif entity_id in entities:
            currency = entities[entity_id].functional_currency
        else:
            currency = "GBP"

        description = str(
            item.get("description") or item.get("memo") or item.get("narration") or ""
        ).strip()
        prepared_by = item.get("prepared_by") or item.get("author")

        raw_lines = item.get("lines") or item.get("entries") or []
        lines = [
            _parse_manual_journal_line(line_idx, raw_line)
            for line_idx, raw_line in enumerate(raw_lines, start=1)
        ]

        total_dr = sum((l.debit for l in lines), Decimal("0.00"))
        lineage = SourceLineage(
            file_name=path.name,
            line_number=idx,
            entity_id=entity_id,
            source_code=journal_id,
            source_currency=currency,
            source_amount=total_dr,
            transformation_step="MANUAL_JE_INGEST",
        )
        journals.append(
            ManualJournalEntry(
                journal_id=journal_id,
                entity_id=entity_id,
                entry_date=parsed_date,
                raw_date=raw_date,
                currency=currency,
                description=description,
                prepared_by=str(prepared_by).strip() if prepared_by is not None else None,
                lines=lines,
                lineage=lineage,
            )
        )
    return journals


def load_data_bundle(data_dir: Path) -> DataBundle:
    """Load and validate all Northwind Group raw files from data_dir."""
    entities: dict[str, EntityMaster] = {}
    for line_num, row in _read_csv_rows(data_dir / "entities.csv"):
        ent_id: Literal["US", "UK", "IN"] = row["entity_id"]  # type: ignore[assignment]
        own_pct = Decimal(row["ownership_pct"]) if row["ownership_pct"] else Decimal("100")
        acq_date = date.fromisoformat(row["acquisition_date"]) if row["acquisition_date"] else None
        entities[ent_id] = EntityMaster(
            entity_id=ent_id,
            legal_name=row["legal_name"],
            country=row["country"],
            functional_currency=row["functional_currency"],  # type: ignore[arg-type]
            ownership_pct=own_pct,
            acquisition_date=acq_date,
            financial_year_end=row["financial_year_end"],
            erp_system=row["erp_system"],
            tb_file=row["tb_file"],
            lineage=SourceLineage(
                file_name="entities.csv",
                line_number=line_num,
                entity_id=ent_id,
                source_code=ent_id,
                source_currency=row["functional_currency"],
                source_amount=own_pct,
                transformation_step="ENTITY_INGEST",
            ),
        )

    group_coa: dict[str, GroupCoaAccount] = {}
    for line_num, row in _read_csv_rows(data_dir / "group_coa.csv"):
        code = row["account_code"]
        group_coa[code] = GroupCoaAccount(
            account_code=code,
            account_name=row["account_name"],
            account_type=row["account_type"],  # type: ignore[arg-type]
            statement=row["statement"],  # type: ignore[arg-type]
            cash_flow_category=row["cash_flow_category"],  # type: ignore[arg-type]
            normal_balance=row["normal_balance"],  # type: ignore[arg-type]
            lineage=SourceLineage(
                file_name="group_coa.csv",
                line_number=line_num,
                entity_id="GROUP",
                source_code=code,
                source_currency="GBP",
                source_amount=Decimal("0.00"),
                transformation_step="COA_INGEST",
            ),
        )

    mappings: dict[str, list[CoaMappingRule]] = {"UK": [], "IN": []}
    for ent_id, fname in (("UK", "map_uk.csv"), ("IN", "map_in.csv")):
        for line_num, row in _read_csv_rows(data_dir / fname):
            mappings[ent_id].append(
                CoaMappingRule(
                    entity_id=ent_id,  # type: ignore[arg-type]
                    local_code=row["local_code"],
                    local_name=row["local_name"],
                    group_code=row["group_code"],
                    lineage=SourceLineage(
                        file_name=fname,
                        line_number=line_num,
                        entity_id=ent_id,
                        source_code=row["local_code"],
                        source_currency=entities[ent_id].functional_currency,
                        source_amount=Decimal("0.00"),
                        transformation_step="MAPPING_INGEST",
                    ),
                )
            )

    trial_balances: dict[str, list[NormalizedTbLine]] = {}
    for ent_id, entity in entities.items():
        trial_balances[ent_id] = normalize_trial_balance(data_dir / entity.tb_file, entity)

    india_monthly_pl: list[IndiaMonthlyPlRecord] = []
    for line_num, row in _read_csv_rows(data_dir / "in_pl_monthly.csv"):
        amt = Decimal(row["amount"])
        dr_cr: Literal["Dr", "Cr"] = row["dr_cr"]  # type: ignore[assignment]
        signed = amt if dr_cr == "Dr" else -amt
        india_monthly_pl.append(
            IndiaMonthlyPlRecord(
                ledger_code=row["ledger_code"],
                ledger_name=row["ledger_name"],
                month=row["month"],
                amount=amt,
                dr_cr=dr_cr,
                signed_amount=signed,
                lineage=SourceLineage(
                    file_name="in_pl_monthly.csv",
                    line_number=line_num,
                    entity_id="IN",
                    source_code=f"{row['ledger_code']}@{row['month']}",
                    source_currency="INR",
                    source_amount=signed,
                    transformation_step="IN_MONTHLY_PL_INGEST",
                ),
            )
        )

    intercompany: list[IntercompanyRecord] = []
    for line_num, row in _read_csv_rows(data_dir / "intercompany.csv"):
        booked_amt = Decimal(row["booked_amount"])
        intercompany.append(
            IntercompanyRecord(
                reporting_entity=row["reporting_entity"],  # type: ignore[arg-type]
                counterparty=row["counterparty"],  # type: ignore[arg-type]
                doc_ref=row["doc_ref"],
                doc_date=date.fromisoformat(row["doc_date"]),
                doc_currency=row["doc_currency"],
                doc_amount=Decimal(row["doc_amount"]),
                booked_currency=row["booked_currency"],
                booked_amount=booked_amt,
                description=row["description"],
                lineage=SourceLineage(
                    file_name="intercompany.csv",
                    line_number=line_num,
                    entity_id=row["reporting_entity"],
                    source_code=row["doc_ref"],
                    source_currency=row["booked_currency"],
                    source_amount=booked_amt,
                    transformation_step="IC_INGEST",
                ),
            )
        )

    subledger_controls: list[SubledgerControlRecord] = []
    for line_num, row in _read_csv_rows(data_dir / "subledger_controls.csv"):
        ctrl_tot = Decimal(row["control_total"])
        subledger_controls.append(
            SubledgerControlRecord(
                entity_id=row["entity_id"],  # type: ignore[arg-type]
                ledger=row["ledger"],
                currency=row["currency"],  # type: ignore[arg-type]
                control_total=ctrl_tot,
                as_of=date.fromisoformat(row["as_of"]),
                lineage=SourceLineage(
                    file_name="subledger_controls.csv",
                    line_number=line_num,
                    entity_id=row["entity_id"],
                    source_code=row["ledger"],
                    source_currency=row["currency"],
                    source_amount=ctrl_tot,
                    transformation_step="SUBLEDGER_INGEST",
                ),
            )
        )

    fx_rates: list[FxRateRecord] = []
    for line_num, row in _read_csv_rows(data_dir / "fx_rates.csv"):
        rate_val = Decimal(row["rate"])
        fx_rates.append(
            FxRateRecord(
                base_currency=row["base_currency"],
                quote_currency=row["quote_currency"],
                rate_type=row["rate_type"],  # type: ignore[arg-type]
                rate=rate_val,
                as_of=row["as_of"],
                convention=row["convention"],
                lineage=SourceLineage(
                    file_name="fx_rates.csv",
                    line_number=line_num,
                    entity_id="GROUP",
                    source_code=f"{row['base_currency']}/{row['quote_currency']}:{row['rate_type']}",
                    source_currency=row["quote_currency"],
                    source_amount=rate_val,
                    transformation_step="FX_INGEST",
                ),
            )
        )

    prior_year_equity: list[PriorYearEquityRecord] = []
    for line_num, row in _read_csv_rows(data_dir / "prior_year_group.csv"):
        amt_gbp = Decimal(row["amount_gbp"])
        prior_year_equity.append(
            PriorYearEquityRecord(
                group_account=row["group_account"],
                account_name=row["account_name"],
                amount_gbp=amt_gbp,
                as_of=date.fromisoformat(row["as_of"]),
                note=row["note"],
                lineage=SourceLineage(
                    file_name="prior_year_group.csv",
                    line_number=line_num,
                    entity_id="GROUP",
                    source_code=row["group_account"],
                    source_currency="GBP",
                    source_amount=amt_gbp,
                    transformation_step="PRIOR_YEAR_EQUITY_INGEST",
                ),
            )
        )

    manual_journals = _load_manual_journals(data_dir / "adjustments.json", entities)

    return DataBundle(
        entities=entities,
        group_coa=group_coa,
        mappings=mappings,
        trial_balances=trial_balances,
        india_monthly_pl=india_monthly_pl,
        intercompany=intercompany,
        subledger_controls=subledger_controls,
        fx_rates=fx_rates,
        prior_year_equity=prior_year_equity,
        manual_journals=manual_journals,
    )


def compute_india_monthly_pl_summary(
    records: list[IndiaMonthlyPlRecord],
    q1_months: tuple[str, ...] = ("2024-04", "2024-05", "2024-06"),
    h2_months: tuple[str, ...] = ("2024-07", "2024-08", "2024-09", "2024-10", "2024-11", "2024-12"),
) -> dict[str, Any]:
    """
    Dynamically aggregate Northwind India P&L from in_pl_monthly.csv into Q1 (pre-acquisition),
    H2 (post-acquisition Jul-Dec 2024), and 9M YTD without hardcoding figures.
    Returns positive profit figures (Cr > Dr -> profit > 0) alongside per-ledger H2 balances.
    """
    q1_signed = sum((r.signed_amount for r in records if r.month in q1_months), Decimal("0.00"))
    h2_signed = sum((r.signed_amount for r in records if r.month in h2_months), Decimal("0.00"))
    ytd_signed = sum((r.signed_amount for r in records), Decimal("0.00"))

    h2_by_ledger: dict[str, Decimal] = {}
    q1_by_ledger: dict[str, Decimal] = {}
    for rec in records:
        if rec.month in h2_months:
            h2_by_ledger[rec.ledger_code] = (
                h2_by_ledger.get(rec.ledger_code, Decimal("0.00")) + rec.signed_amount
            )
        elif rec.month in q1_months:
            q1_by_ledger[rec.ledger_code] = (
                q1_by_ledger.get(rec.ledger_code, Decimal("0.00")) + rec.signed_amount
            )

    return {
        "q1_pre_acq_profit_inr": -q1_signed,
        "h2_pre_je_profit_inr": -h2_signed,
        "ytd_9m_profit_inr": -ytd_signed,
        "q1_by_ledger_signed": q1_by_ledger,
        "h2_by_ledger_signed": h2_by_ledger,
    }
