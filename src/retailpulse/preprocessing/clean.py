"""Deterministic cleaning of the UCI Online Retail data. See docs/data-quality.md.

Policy summary (nothing is dropped silently):

* Rows that cannot be used at all are *rejected*: written to the rejected file with a reason
  and counted in the report. Reasons: missing invoice / stock code, unparseable date,
  non-numeric quantity or price, and exact duplicates (first occurrence is kept).
* Everything else is kept in the processed output and *flagged*: cancellations, adjustments,
  negative quantity, non-positive price, missing description, missing customer.
* ``is_valid_sale`` marks rows safe to use for revenue analytics.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile

import pandas as pd
from openpyxl.utils.exceptions import InvalidFileException

SOURCE_COLUMNS = (
    "InvoiceNo",
    "StockCode",
    "Description",
    "Quantity",
    "InvoiceDate",
    "UnitPrice",
    "CustomerID",
    "Country",
)

# Source field -> normalized column name.
COLUMN_MAP = {
    "InvoiceNo": "invoice_no",
    "StockCode": "stock_code",
    "Description": "description",
    "Quantity": "quantity",
    "InvoiceDate": "invoice_date",
    "UnitPrice": "unit_price",
    "CustomerID": "customer_id",
    "Country": "country",
}

KEY_COLUMNS = list(COLUMN_MAP.values())

OUTPUT_COLUMNS = [
    "source_row",
    *KEY_COLUMNS,
    "line_revenue",
    "invoice_type",
    "is_cancellation",
    "is_negative_quantity",
    "is_nonpositive_price",
    "is_missing_description",
    "is_missing_customer",
    "is_valid_sale",
]

DATE_FORMAT_OUT = "%Y-%m-%d %H:%M:%S"


class SchemaError(ValueError):
    """Raised when the input does not have the expected columns."""


@dataclass(frozen=True)
class CleaningConfig:
    drop_exact_duplicates: bool = True
    # Explicit formats tried in order for string dates. Native datetimes are accepted as-is.
    date_formats: tuple[str, ...] = ("%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M")
    cancellation_prefix: str = "C"
    adjustment_prefix: str = "A"
    revenue_decimals: int = 2


@dataclass
class CleanResult:
    clean: pd.DataFrame
    rejected: pd.DataFrame
    standardized: pd.DataFrame
    report: dict = field(default_factory=dict)


def validate_columns(columns) -> None:
    missing = [c for c in SOURCE_COLUMNS if c not in set(columns)]
    if missing:
        raise SchemaError(
            f"Missing required column(s): {', '.join(missing)}. "
            f"Expected: {', '.join(SOURCE_COLUMNS)}. Found: {', '.join(map(str, columns))}."
        )


def _blank_to_na(s: pd.Series) -> pd.Series:
    """Strip whitespace; empty strings and NaN become <NA>. Always returns string dtype."""
    out = s.astype("string").str.strip()
    return out.mask(out == "")


def _clean_customer_id(s: pd.Series) -> pd.Series:
    out = _blank_to_na(s)
    # Excel stores IDs as numbers; "17850.0" -> "17850". Missing stays missing.
    return out.str.replace(r"\.0+$", "", regex=True)


def parse_dates(s: pd.Series, formats: tuple[str, ...]) -> pd.Series:
    """Parse with explicit formats; anything unparseable becomes NaT (never guessed)."""
    if pd.api.types.is_datetime64_any_dtype(s):
        return s.astype("datetime64[ns]")
    result = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    native = s.map(lambda v: isinstance(v, datetime))
    if native.any():
        result[native] = pd.to_datetime(s[native].tolist(), errors="coerce")
    text = _blank_to_na(s.where(~native))
    for fmt in formats:
        todo = result.isna() & text.notna()
        if not todo.any():
            break
        result[todo] = pd.to_datetime(text[todo], format=fmt, errors="coerce")
    return result


def standardize(raw: pd.DataFrame, config: CleaningConfig) -> pd.DataFrame:
    """Rename, type and flag every input row. No rows are removed here."""
    validate_columns(raw.columns)
    df = raw[list(SOURCE_COLUMNS)].rename(columns=COLUMN_MAP).copy()
    df.insert(0, "source_row", range(2, len(df) + 2))  # 1-based sheet row; row 1 is the header

    df["invoice_no"] = _blank_to_na(df["invoice_no"])
    df["stock_code"] = _blank_to_na(df["stock_code"])
    df["description"] = _blank_to_na(df["description"])
    df["country"] = _blank_to_na(df["country"])
    df["customer_id"] = _clean_customer_id(df["customer_id"])
    df["invoice_date"] = parse_dates(df["invoice_date"], config.date_formats)
    qty_raw, price_raw = df["quantity"], df["unit_price"]
    df["quantity"] = pd.to_numeric(qty_raw, errors="coerce")
    df["unit_price"] = pd.to_numeric(price_raw, errors="coerce")
    bad_qty = df["quantity"].isna() & qty_raw.notna()
    bad_price = df["unit_price"].isna() & price_raw.notna()

    reason = pd.Series(pd.NA, index=df.index, dtype="string")

    def reject(mask: pd.Series, why: str) -> None:
        nonlocal reason
        reason = reason.mask(mask & reason.isna(), why)

    reject(df["invoice_no"].isna(), "missing_invoice_no")
    reject(df["stock_code"].isna(), "missing_stock_code")
    reject(df["invoice_date"].isna(), "invalid_date")
    reject(df["quantity"].isna() | bad_qty, "invalid_quantity")
    reject(df["unit_price"].isna() | bad_price, "invalid_unit_price")
    if config.drop_exact_duplicates:
        candidates = df[reason.isna()]
        dup = candidates.duplicated(subset=KEY_COLUMNS, keep="first")
        dup_idx = candidates.index[dup]
        reject(df.index.isin(dup_idx), "exact_duplicate")
    df["reject_reason"] = reason

    inv = df["invoice_no"].fillna("")
    cancel = inv.str.startswith(config.cancellation_prefix)
    adjust = inv.str.startswith(config.adjustment_prefix)
    df["invoice_type"] = "sale"
    df.loc[adjust, "invoice_type"] = "adjustment"
    df.loc[cancel, "invoice_type"] = "cancellation"
    df["is_cancellation"] = cancel
    df["is_negative_quantity"] = df["quantity"] < 0
    df["is_nonpositive_price"] = df["unit_price"] <= 0
    df["is_missing_description"] = df["description"].isna()
    df["is_missing_customer"] = df["customer_id"].isna()
    df["line_revenue"] = (df["quantity"] * df["unit_price"]).round(config.revenue_decimals)
    df["is_valid_sale"] = (
        (df["invoice_type"] == "sale") & (df["quantity"] > 0) & (df["unit_price"] > 0)
    )
    return df


def _missing_counts(raw: pd.DataFrame) -> dict[str, int]:
    """Null or blank counts per *source* column, measured on the unmodified input."""
    out = {}
    for col in SOURCE_COLUMNS:
        s = raw[col]
        blank = s.astype("string").str.strip().eq("").fillna(False)
        out[col] = int((s.isna() | blank).sum())
    return out


def build_report(raw: pd.DataFrame, std: pd.DataFrame, clean: pd.DataFrame) -> dict:
    rejected = std[std["reject_reason"].notna()]
    reasons = rejected["reject_reason"].value_counts().sort_index()
    failures: list[str] = []
    if len(clean) + len(rejected) != len(raw):
        failures.append("row_count_reconciliation_failed")
    if clean["source_row"].duplicated().any():
        failures.append("duplicate_source_row_in_output")
    valid = clean[clean["is_valid_sale"]]
    return {
        "input_rows": int(len(raw)),
        "output_rows": int(len(clean)),
        "rejected_rows": int(len(rejected)),
        "rejected_by_reason": {k: int(v) for k, v in reasons.items()},
        "exact_duplicate_rows": int((std["reject_reason"] == "exact_duplicate").sum()),
        "missing_values_input": _missing_counts(raw),
        "cancellation_rows": int(clean["is_cancellation"].sum()),
        "adjustment_rows": int((clean["invoice_type"] == "adjustment").sum()),
        "negative_quantity_rows": int(clean["is_negative_quantity"].sum()),
        "nonpositive_price_rows": int(clean["is_nonpositive_price"].sum()),
        "missing_description_rows": int(clean["is_missing_description"].sum()),
        "missing_customer_rows": int(clean["is_missing_customer"].sum()),
        "valid_sale_rows": int(len(valid)),
        "valid_sale_revenue": round(float(valid["line_revenue"].sum()), 2),
        "invoice_date_min": _fmt(clean["invoice_date"].min()),
        "invoice_date_max": _fmt(clean["invoice_date"].max()),
        "validation_failures": failures,
    }


def _fmt(ts) -> str | None:
    return None if pd.isna(ts) else ts.strftime(DATE_FORMAT_OUT)


def clean_dataframe(raw: pd.DataFrame, config: CleaningConfig | None = None) -> CleanResult:
    config = config or CleaningConfig()
    std = standardize(raw, config)
    clean = std[std["reject_reason"].isna()][OUTPUT_COLUMNS].reset_index(drop=True)
    rejected = std[std["reject_reason"].notna()][[*OUTPUT_COLUMNS[:9], "reject_reason"]]
    rejected = rejected.reset_index(drop=True)
    report = build_report(raw, std, clean)
    return CleanResult(clean=clean, rejected=rejected, standardized=std, report=report)


def read_workbook(path: Path) -> pd.DataFrame:
    """Read the first sheet of the source workbook, keeping identifier columns as text."""
    try:
        df = pd.read_excel(
            path,
            engine="openpyxl",
            dtype={"InvoiceNo": str, "StockCode": str, "CustomerID": str, "Description": str},
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"{path} not found. Run `retailpulse data download` first."
        ) from exc
    except (BadZipFile, InvalidFileException) as exc:
        raise SchemaError(
            f"{path} is not a readable Excel workbook (corrupt or partial download?). "
            "Re-run `retailpulse data download --force`."
        ) from exc
    validate_columns(df.columns)
    return df


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()
