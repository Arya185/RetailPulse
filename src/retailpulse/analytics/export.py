"""Export the deterministic Python reference baselines (CSV files plus a checksum manifest).

The dashboard reads these exports, and Hive results are reconciled against them
(``retailpulse hive compare``).

Reads the cleaned CSV, runs the four reference functions and writes one CSV per result plus
``manifest.json``. Nothing here is hard-coded: expected totals used for validation come from an
independent pure-Python pass over the cleaned CSV (``Decimal``, no pandas) and, when present,
from ``quality_report.json`` next to it.

Format conventions (stable, so regenerated exports can be diffed or hashed):

* UTF-8, ``\\n`` line endings, header row, comma separator, minimal quoting.
* Money and other ``Decimal`` values are written as exact decimal text (``0.30``), never via
  binary floating point. Integers are plain digits. Booleans are ``true``/``false``. Missing
  values are empty fields.
* Columns follow the reference function's column list; rows keep the function's documented
  deterministic order (month, revenue then country, revenue rank, customer id).
* The generation timestamp appears only in ``manifest.json``, never in the tables.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from importlib import metadata
from pathlib import Path

import pandas as pd

from retailpulse.analytics.reference import (
    COUNTRY_COLUMNS,
    MONTHLY_COLUMNS,
    PRODUCT_COLUMNS,
    RFM_COLUMNS,
    alpha_only_summary,
    country_sales,
    customer_rfm,
    monthly_revenue,
    rfm_reconciliation,
    rfm_snapshot_date,
    top_products,
)

CLEAN_NAME = "online_retail_clean.csv"
REPORT_NAME = "quality_report.json"
MANIFEST_NAME = "manifest.json"
BOOL_COLS = ("is_cancellation", "is_negative_quantity", "is_nonpositive_price",
             "is_missing_description", "is_missing_customer", "is_valid_sale")
TEXT_COLS = ("invoice_no", "stock_code", "description", "customer_id", "country",
             "invoice_type", "line_revenue", "invoice_date")

EXPORTS: dict[str, tuple[str, Callable[[pd.DataFrame], pd.DataFrame], list[str]]] = {
    "monthly_revenue": ("monthly_revenue.csv", monthly_revenue, MONTHLY_COLUMNS),
    "country_sales": ("country_sales.csv", country_sales, COUNTRY_COLUMNS),
    "top_products": ("top_products.csv", top_products, PRODUCT_COLUMNS),
    "customer_rfm": ("customer_rfm.csv", customer_rfm, RFM_COLUMNS),
}


class ExportError(RuntimeError):
    """Raised when the source is unusable or a validation check fails (nothing is written)."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_clean(path: Path) -> pd.DataFrame:
    """Read the cleaned CSV. Text columns stay text and only an empty field is missing."""
    try:
        df = pd.read_csv(
            path,
            dtype={**dict.fromkeys(TEXT_COLS, str), **dict.fromkeys(BOOL_COLS, bool)},
            keep_default_na=False,
            na_values=[""],
        )
    except FileNotFoundError as exc:
        raise ExportError(f"{path} not found. Run `retailpulse data clean` first.") from exc
    missing = [c for c in (*TEXT_COLS, *BOOL_COLS, "quantity") if c not in df.columns]
    if missing:
        raise ExportError(
            f"{path} is not a cleaned retail CSV: missing column(s) {', '.join(missing)}. "
            "Run `retailpulse data clean` first."
        )
    return df


def independent_totals(path: Path) -> dict:
    """Totals from the CSV text alone (csv module + Decimal), independent of the reference code."""
    rows = valid_rows = units = 0
    revenue = Decimal("0")
    with path.open(newline="", encoding="utf-8") as fh:
        for rec in csv.DictReader(fh):
            rows += 1
            if rec["is_valid_sale"] == "True":
                valid_rows += 1
                units += int(rec["quantity"])
                revenue += Decimal(rec["line_revenue"])
    return {"rows": rows, "valid_rows": valid_rows, "valid_units": units, "valid_revenue": revenue}


def cell(v) -> str:
    """Canonical text for one value (see module docstring)."""
    if hasattr(v, "item"):
        v = v.item()
    if v is None or v is pd.NA or (isinstance(v, float) and v != v):
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, int):
        return str(v)
    return str(v)


def write_table(df: pd.DataFrame, columns: list[str], path: Path) -> None:
    if list(df.columns) != columns:
        raise ExportError(f"{path.name}: columns {list(df.columns)} != expected {columns}")
    tmp = path.with_name(path.name + ".part")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(columns)
        for row in df.itertuples(index=False, name=None):
            w.writerow([cell(v) for v in row])
    os.replace(tmp, path)


def count_data_rows(path: Path) -> tuple[list[str], int]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        return header, sum(1 for _ in reader)


def _check(name: str, expected, actual) -> dict:
    return {"name": name, "expected": str(expected), "actual": str(actual),
            "passed": expected == actual}


def package_versions() -> dict:
    out = {"python": platform.python_version()}
    for pkg in ("pandas", "numpy", "openpyxl", "retailpulse"):
        try:
            out[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            out[pkg] = None
    return out


def compute_results(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {key: fn(df) for key, (_, fn, _) in EXPORTS.items()}


def validate(df: pd.DataFrame, results: dict[str, pd.DataFrame], truth: dict,
             report: dict | None) -> list[dict]:
    """Checks against the independent CSV pass (and the quality report when available)."""
    total, units = truth["valid_revenue"], truth["valid_units"]
    monthly, country = results["monthly_revenue"], results["country_sales"]
    products = results["top_products"]
    checks = [
        _check("csv_rows_equal_reference_input_rows", truth["rows"], len(df)),
        _check("monthly_gross_revenue_total", total, monthly["gross_revenue"].sum()),
        _check("country_revenue_total", total, country["gross_revenue"].sum()),
        _check("product_revenue_total", total, products["gross_revenue"].sum()),
        _check("monthly_valid_units_total", units, int(monthly["valid_units"].sum())),
        _check("country_valid_units_total", units, int(country["valid_units"].sum())),
        _check("product_valid_units_total", units, int(products["valid_units"].sum())),
    ]
    rec = rfm_reconciliation(df, results["customer_rfm"])
    checks += [
        _check("rfm_known_plus_unattributed_revenue", total,
               rec["known_customer_revenue"] + rec["unattributed_revenue"]),
        _check("rfm_reconciliation_flag", True, rec["reconciles"]),
    ]
    prod = products
    checks += [
        _check("product_revenue_rank_is_permutation_of_1_to_n", True,
               sorted(prod["revenue_rank"].tolist()) == list(range(1, len(prod) + 1))),
        _check("product_unit_rank_is_permutation_of_1_to_n", True,
               sorted(prod["unit_rank"].tolist()) == list(range(1, len(prod) + 1))),
        _check("rfm_customer_ids_unique", True,
               bool(results["customer_rfm"]["customer_id"].is_unique)),
    ]
    if report is not None:
        checks += [
            _check("quality_report_output_rows", report["output_rows"], truth["rows"]),
            _check("quality_report_valid_sale_rows", report["valid_sale_rows"],
                   truth["valid_rows"]),
            _check("quality_report_valid_sale_revenue", Decimal(str(report["valid_sale_revenue"])),
                   total),
        ]
    return checks


def export_reference(clean_csv: Path, out_dir: Path) -> dict:
    """Compute, validate and write the baselines. Returns the manifest dict.

    Validation runs before anything is written; a failed check raises ExportError and leaves
    ``out_dir`` untouched.
    """
    df = load_clean(clean_csv)
    truth = independent_totals(clean_csv)
    report_path = clean_csv.parent / REPORT_NAME
    report = json.loads(report_path.read_text()) if report_path.exists() else None
    results = compute_results(df)
    checks = validate(df, results, truth, report)
    failed = [c for c in checks if not c["passed"]]
    if failed:
        lines = "; ".join(
            f"{c['name']}: expected {c['expected']}, got {c['actual']}" for c in failed
        )
        raise ExportError(f"validation failed, nothing written: {lines}")

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for key, (filename, _, columns) in EXPORTS.items():
        path = out_dir / filename
        write_table(results[key], columns, path)
        header, n = count_data_rows(path)
        if header != columns or n != len(results[key]):
            raise ExportError(f"{filename}: read-back mismatch ({n} rows, header {header})")
        files[filename] = {"reference_function": key, "rows": n, "columns": columns,
                           "sha256": sha256_file(path)}
    snapshot = rfm_snapshot_date(df)
    alpha = alpha_only_summary(results["top_products"])
    manifest = {
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": {
            "path": str(clean_csv),
            "sha256": sha256_file(clean_csv),
            "rows": truth["rows"],
            "quality_report_present": report is not None,
        },
        "reference_module": "retailpulse.analytics.reference",
        "reference_functions": {k: v[1].__name__ for k, v in EXPORTS.items()},
        "exports": files,
        "summary": {
            "valid_sale_rows": truth["valid_rows"],
            "valid_sale_revenue": format(truth["valid_revenue"], "f"),
            "valid_units": truth["valid_units"],
            "rfm_snapshot_date": None if snapshot is None else snapshot.strftime("%Y-%m-%d"),
            "alpha_only_codes": alpha["codes"],
        },
        "checks": checks,
        "formats": {"encoding": "utf-8", "newline": "\\n", "decimal": "exact text, no floats",
                    "boolean": "true/false", "missing": "empty field"},
        "package_versions": package_versions(),
        "regenerate": "retailpulse analytics export-reference",
    }
    tmp = out_dir / (MANIFEST_NAME + ".part")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, out_dir / MANIFEST_NAME)
    return manifest
