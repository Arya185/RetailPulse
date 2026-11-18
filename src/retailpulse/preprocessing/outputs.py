"""Writing and re-validating pipeline outputs (local files only; no HDFS)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from retailpulse.preprocessing.clean import (
    COLUMN_MAP,
    DATE_FORMAT_OUT,
    OUTPUT_COLUMNS,
    CleaningConfig,
    CleanResult,
)

CLEAN_CSV = "online_retail_clean.csv"
REJECTED_CSV = "online_retail_rejected.csv"
STANDARDIZED_CSV = "online_retail_standardized.csv"
CLEAN_PARQUET = "online_retail_clean.parquet"
REPORT_JSON = "quality_report.json"
SCHEMA_JSON = "schema.json"

ID_DTYPES = {"invoice_no": str, "stock_code": str, "customer_id": str, "description": str}


def _atomic(path: Path, writer) -> None:
    tmp = path.with_name(path.name + ".part")
    writer(tmp)
    os.replace(tmp, path)


def _csv(df: pd.DataFrame, path: Path) -> None:
    _atomic(
        path,
        lambda tmp: df.to_csv(
            tmp, index=False, lineterminator="\n", date_format=DATE_FORMAT_OUT
        ),
    )


def _json(obj: dict, path: Path) -> None:
    _atomic(
        path, lambda tmp: tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")
    )


def parquet_available() -> bool:
    try:
        import pyarrow  # noqa: F401
    except ImportError:
        return False
    return True


def write_outputs(
    result: CleanResult,
    processed_dir: Path,
    interim_dir: Path,
    *,
    config: CleaningConfig,
    source_file: str | None = None,
    source_sha256: str | None = None,
    parquet: bool = False,
) -> dict[str, Path]:
    """Write all outputs deterministically (same input -> byte-identical files)."""
    processed_dir.mkdir(parents=True, exist_ok=True)
    interim_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "standardized": interim_dir / STANDARDIZED_CSV,
        "clean": processed_dir / CLEAN_CSV,
        "rejected": processed_dir / REJECTED_CSV,
        "report": processed_dir / REPORT_JSON,
        "schema": processed_dir / SCHEMA_JSON,
    }
    _csv(result.standardized, paths["standardized"])
    _csv(result.clean, paths["clean"])
    _csv(result.rejected, paths["rejected"])
    _json(
        {
            **result.report,
            "source_file": source_file,
            "source_sha256": source_sha256,
            "config": {
                k: list(v) if isinstance(v, tuple) else v for k, v in asdict(config).items()
            },
        },
        paths["report"],
    )
    _json(
        {
            "source_to_clean_column_map": COLUMN_MAP,
            "columns": {c: str(result.clean[c].dtype) for c in OUTPUT_COLUMNS},
            "notes": {
                "line_revenue": "round(quantity * unit_price, 2); negative for cancellations",
                "invoice_no": "text; 'C' prefix = cancellation, 'A' prefix = adjustment",
                "customer_id": "text; empty = unknown customer (never imputed)",
                "source_row": "1-based worksheet row of the original record (header is row 1)",
            },
        },
        paths["schema"],
    )
    if parquet:
        if not parquet_available():
            raise RuntimeError(
                "pyarrow is not installed. Install with: uv pip install -e '.[parquet]'"
            )
        paths["parquet"] = processed_dir / CLEAN_PARQUET
        _atomic(paths["parquet"], lambda tmp: result.clean.to_parquet(tmp, index=False))
    return paths


def validate_processed(processed_dir: Path) -> list[str]:
    """Re-check written outputs; returns a list of failure messages (empty = OK)."""
    clean_p = processed_dir / CLEAN_CSV
    rej_p = processed_dir / REJECTED_CSV
    rep_p = processed_dir / REPORT_JSON
    missing = [p.name for p in (clean_p, rej_p, rep_p) if not p.exists()]
    if missing:
        return [f"missing output file(s): {', '.join(missing)}. Run `retailpulse data clean`."]
    failures: list[str] = []
    try:
        clean = pd.read_csv(clean_p, dtype=ID_DTYPES, keep_default_na=True)
        rejected = pd.read_csv(rej_p, dtype=ID_DTYPES)
        report = json.loads(rep_p.read_text())
    except (pd.errors.EmptyDataError, pd.errors.ParserError, ValueError) as exc:
        return [f"an output file is empty or unreadable ({exc}). Run `retailpulse data clean`."]
    if list(clean.columns) != OUTPUT_COLUMNS:
        failures.append("clean file columns differ from the documented schema")
        return failures
    if len(clean) != report["output_rows"]:
        failures.append(f"output_rows {report['output_rows']} != file rows {len(clean)}")
    if len(rejected) != report["rejected_rows"]:
        failures.append(f"rejected_rows {report['rejected_rows']} != file rows {len(rejected)}")
    if report["input_rows"] != len(clean) + len(rejected):
        failures.append("input_rows != output_rows + rejected_rows")
    if clean["source_row"].duplicated().any():
        failures.append("duplicate source_row values in clean output")
    if clean.duplicated(subset=[c for c in clean.columns if c != "source_row"]).any():
        failures.append("exact duplicate records remain in clean output")
    if clean["invoice_no"].isna().any():
        failures.append("clean output has missing invoice_no")
    if pd.to_datetime(clean["invoice_date"], format=DATE_FORMAT_OUT, errors="coerce").isna().any():
        failures.append("clean output has unparseable invoice_date")
    calc = (clean["quantity"] * clean["unit_price"]).round(2)
    if not (calc - clean["line_revenue"]).abs().lt(0.005).all():
        failures.append("line_revenue != quantity * unit_price for some rows")
    cancel_ok = clean["invoice_no"].str.startswith("C").eq(clean["is_cancellation"].astype(bool))
    if not cancel_ok.all():
        failures.append("is_cancellation inconsistent with invoice_no prefix")
    failures.extend(report.get("validation_failures", []))
    return failures
