"""Dashboard data layer: load and verify the Python reference exports. No Streamlit imports.

The exports in ``data/reference/`` are written by ``retailpulse analytics export-reference``.
Before any data is accepted this module checks, in this order: the manifest exists and has the
expected structure and no failed checks; every export file exists; every file's SHA-256 matches
the manifest; every header matches the expected columns and the manifest; every cell parses
strictly; row counts match the manifest; and the tables agree with the manifest's valid-sale
revenue. The first problem found is raised as ``ReferenceDataError`` with an actionable message.

Money is parsed to ``decimal.Decimal`` from the exact export text and is never rounded.
Floating point exists only in the ``*_chart_frame`` / count helpers at the bottom, which are
for plotting and say so. Identifiers (``stock_code``, ``customer_id``) are pandas ``string``
columns, never numbers.

These are Python reference results. Nothing here is Hive output.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from retailpulse.analytics.export import EXPORTS, MANIFEST_NAME, sha256_file
from retailpulse.config import Settings

HINT = "Run: retailpulse analytics export-reference"
DERIVED_NOTE = (
    "Derived, not exported: manifest valid-sale revenue minus the sum of customer monetary "
    "values (valid-sale revenue on rows with no customer id)."
)
KIND_BY_TABLE: dict[str, dict[str, str]] = {
    "monthly_revenue": {
        "month": "month", "gross_revenue": "decimal", "valid_invoices": "int",
        "valid_units": "int", "known_customers": "int", "avg_order_value": "decimal_opt",
        "cancellation_revenue": "decimal", "cancellation_invoices": "int",
        "gross_plus_cancellations": "decimal", "negative_quantity_noncancel_rows": "int",
        "nonpositive_price_rows": "int", "is_partial_month": "bool",
    },
    "country_sales": {
        "country": "str", "gross_revenue": "decimal", "valid_invoices": "int",
        "valid_units": "int", "known_customers": "int", "revenue_share_pct": "decimal_opt",
    },
    "top_products": {
        "stock_code": "str", "description": "str_opt", "gross_revenue": "decimal",
        "valid_units": "int", "valid_invoices": "int", "revenue_rank": "int",
        "unit_rank": "int", "is_alpha_only_code": "bool",
    },
    "customer_rfm": {
        "customer_id": "str", "recency_days": "int", "frequency": "int", "monetary": "decimal",
        "r_score": "int", "f_score": "int", "m_score": "int",
    },
}
_MANIFEST_REQUIRED = ("exports", "source", "summary", "checks", "generated_at_utc")
_SUMMARY_REQUIRED = ("valid_sale_revenue", "valid_sale_rows", "valid_units", "rfm_snapshot_date")
_DECIMAL = re.compile(r"-?\d+(\.\d+)?")
_INT = re.compile(r"-?\d+")
_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


class ReferenceDataError(RuntimeError):
    """The reference exports are missing, inconsistent or malformed."""


@dataclass(frozen=True)
class DerivedFigures:
    """Figures computed here from verified data (see ``DERIVED_NOTE``)."""

    valid_sale_revenue: Decimal  # from the manifest summary
    known_customer_revenue: Decimal  # sum of customer monetary values
    unattributed_revenue: Decimal  # valid_sale_revenue - known_customer_revenue
    note: str = DERIVED_NOTE


@dataclass(frozen=True)
class ReferenceData:
    """Verified reference data.

    ``monthly``, ``countries``, ``products`` and ``customers`` hold the four exports with
    ``Decimal`` money (object columns), ``string`` identifiers, ``int64`` counts and ``bool``
    flags. ``manifest`` is the parsed manifest. ``directory`` is where they were read from.
    """

    directory: Path | None
    manifest: dict
    monthly: pd.DataFrame
    countries: pd.DataFrame
    products: pd.DataFrame
    customers: pd.DataFrame
    derived: DerivedFigures
    source: str = "python"  # "python": reference exports; "hive": live HiveServer2 queries
    hive: dict | None = None  # provenance of a live Hive load (see retailpulse.hive_source)


# --------------------------------------------------------------------------- paths


def project_root() -> Path:
    """Nearest ancestor of this file that holds ``pyproject.toml`` (else the current directory)."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd()


def default_reference_dir(env: Mapping[str, str] | None = None) -> Path:
    """``<data dir>/reference``. A relative data dir (``RETAILPULSE_DATA_DIR``, default ``data``)
    is resolved against the project root, so the result does not depend on the caller's cwd."""
    data_dir = Settings.from_env(env).data_dir
    if not data_dir.is_absolute():
        data_dir = project_root() / data_dir
    return data_dir / "reference"


# --------------------------------------------------------------------------- manifest


def _read_manifest(directory: Path) -> dict:
    path = directory / MANIFEST_NAME
    if not path.is_file():
        raise ReferenceDataError(f"{path} not found. {HINT}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ReferenceDataError(f"{path} is not valid JSON ({exc}). {HINT}") from exc
    if not isinstance(manifest, dict):
        raise ReferenceDataError(f"{path} must contain a JSON object. {HINT}")
    missing = [k for k in _MANIFEST_REQUIRED if k not in manifest]
    if missing:
        raise ReferenceDataError(f"manifest is missing key(s): {', '.join(missing)}. {HINT}")
    if not isinstance(manifest["exports"], dict) or not isinstance(manifest["summary"], dict):
        raise ReferenceDataError(f"manifest 'exports' and 'summary' must be objects. {HINT}")
    if not isinstance(manifest["checks"], list):
        raise ReferenceDataError(f"manifest 'checks' must be a list. {HINT}")
    missing = [k for k in _SUMMARY_REQUIRED if k not in manifest["summary"]]
    if missing:
        raise ReferenceDataError(f"manifest summary is missing: {', '.join(missing)}. {HINT}")
    failed = [
        c.get("name", "?") if isinstance(c, dict) else "?"
        for c in manifest["checks"]
        if not (isinstance(c, dict) and c.get("passed") is True)
    ]
    if failed:
        raise ReferenceDataError(
            f"manifest records failed validation check(s): {', '.join(failed)}. {HINT}"
        )
    for filename, _, columns in EXPORTS.values():
        info = manifest["exports"].get(filename)
        if not isinstance(info, dict) or not {"rows", "columns", "sha256"} <= set(info):
            raise ReferenceDataError(f"manifest has no complete entry for {filename}. {HINT}")
        if info["columns"] != columns:
            raise ReferenceDataError(
                f"manifest columns for {filename} are {info['columns']}, expected {columns}"
            )
    return manifest


# --------------------------------------------------------------------------- parsing


def parse_decimal(raw: str) -> Decimal:
    """Exact plain decimal text only (no exponent, spaces, NaN or thousands separators)."""
    if not _DECIMAL.fullmatch(raw):
        raise ValueError(f"expected plain decimal text, got {raw!r}")
    try:
        return Decimal(raw)
    except InvalidOperation as exc:  # pragma: no cover - the regex already guards this
        raise ValueError(f"invalid decimal {raw!r}") from exc


def parse_int(raw: str) -> int:
    if not _INT.fullmatch(raw):
        raise ValueError(f"expected an integer, got {raw!r}")
    return int(raw)


def parse_bool(raw: str) -> bool:
    if raw == "true":
        return True
    if raw == "false":
        return False
    raise ValueError(f"expected 'true' or 'false', got {raw!r}")


def _parse_cell(kind: str, raw: str):
    if kind == "decimal":
        return parse_decimal(raw)
    if kind == "decimal_opt":
        return None if raw == "" else parse_decimal(raw)
    if kind == "int":
        return parse_int(raw)
    if kind == "bool":
        return parse_bool(raw)
    if kind == "str_opt":
        return None if raw == "" else raw
    if kind == "month":
        if not _MONTH.fullmatch(raw):
            raise ValueError(f"expected YYYY-MM, got {raw!r}")
        return raw
    if raw == "":  # kind == "str": required
        raise ValueError("expected a non-empty value")
    return raw


def _column(kind: str, values: list) -> pd.Series:
    if kind in ("str", "str_opt", "month"):
        return pd.Series(values, dtype="string")
    if kind == "int":
        return pd.Series(values, dtype="int64")
    if kind == "bool":
        return pd.Series(values, dtype="bool")
    return pd.Series(values, dtype="object")  # Decimal / None


def parse_table(name: str, header: list[str] | None, records, columns: list[str],
                kinds: dict[str, str], rows: int | None = None) -> pd.DataFrame:
    """Strictly parse already-split records (the CSV reader and the Hive reader share this).

    ``header`` must equal ``columns``; every record needs one field per column and every cell
    must parse as its kind. ``rows``, when given, is the expected number of data rows.
    """
    if header != columns:
        raise ReferenceDataError(
            f"{name}: header {header} does not match expected columns {columns}. {HINT}"
        )
    values: dict[str, list] = {c: [] for c in columns}
    for line_no, rec in enumerate(records, start=2):
        if len(rec) != len(columns):
            raise ReferenceDataError(
                f"{name} line {line_no}: {len(rec)} fields, expected {len(columns)}"
            )
        for column, raw in zip(columns, rec, strict=True):
            try:
                values[column].append(_parse_cell(kinds[column], raw))
            except ValueError as exc:
                raise ReferenceDataError(
                    f"{name} line {line_no}, column '{column}': {exc}"
                ) from exc
    count = len(values[columns[0]])
    if rows is not None and count != rows:
        raise ReferenceDataError(f"{name}: {count} data rows, manifest says {rows}")
    return pd.DataFrame({c: _column(kinds[c], values[c]) for c in columns})


def _read_table(path: Path, columns: list[str], kinds: dict[str, str], rows: int) -> pd.DataFrame:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        return parse_table(path.name, header, reader, columns, kinds, rows)


def check_consistency(frames: dict[str, pd.DataFrame], total: Decimal) -> Decimal:
    """The cross-table checks shared by both sources; returns the known-customer revenue.

    Monthly, country and product revenue must each equal the valid-sale revenue, and the customers'
    monetary total can not exceed it.
    """
    for key, label in (("monthly_revenue", "monthly"), ("country_sales", "country"),
                       ("top_products", "product")):
        got = sum(frames[key]["gross_revenue"], Decimal(0))
        if got != total:
            raise ReferenceDataError(
                f"{label} revenue {got} does not equal valid-sale revenue {total}"
            )
    known = sum(frames["customer_rfm"]["monetary"], Decimal(0))
    if known > total:
        raise ReferenceDataError(
            f"customer monetary total {known} exceeds valid-sale revenue {total}"
        )
    return known


# --------------------------------------------------------------------------- loading


def load_reference(directory: Path | str | None = None) -> ReferenceData:
    """Load and verify the reference exports (see the module docstring for the order)."""
    directory = Path(directory) if directory is not None else default_reference_dir()
    manifest = _read_manifest(directory)

    missing = [fn for fn, _, _ in EXPORTS.values() if not (directory / fn).is_file()]
    if missing:
        raise ReferenceDataError(f"missing export file(s) in {directory}: {', '.join(missing)}. "
                                 f"{HINT}")
    for filename, _, _ in EXPORTS.values():  # hashes before any parsing
        expected = manifest["exports"][filename]["sha256"]
        actual = sha256_file(directory / filename)
        if actual != expected:
            raise ReferenceDataError(
                f"checksum mismatch for {filename}: manifest {expected[:16]}..., file "
                f"{actual[:16]}.... The file changed after export. {HINT}"
            )
    frames = {}
    for key, (filename, _, columns) in EXPORTS.items():
        info = manifest["exports"][filename]
        frames[key] = _read_table(directory / filename, columns, KIND_BY_TABLE[key], info["rows"])

    try:
        total = parse_decimal(str(manifest["summary"]["valid_sale_revenue"]))
    except ValueError as exc:
        raise ReferenceDataError(f"manifest summary valid_sale_revenue: {exc}") from exc
    known = check_consistency(frames, total)
    return ReferenceData(
        directory=directory,
        manifest=manifest,
        monthly=frames["monthly_revenue"],
        countries=frames["country_sales"],
        products=frames["top_products"],
        customers=frames["customer_rfm"],
        derived=DerivedFigures(total, known, total - known),
    )


def source_status(manifest: dict, root: Path | None = None) -> str:
    """Whether the cleaned CSV the exports came from still has the recorded SHA-256.

    Returns ``"matches"``, ``"changed"`` (exports may be stale) or ``"unavailable"`` (the file is
    not there). The manifest path is resolved against the project root, not the cwd.
    """
    path = Path(manifest["source"]["path"])
    if not path.is_absolute():
        path = (root or project_root()) / path
    if not path.is_file():
        return "unavailable"
    return "matches" if sha256_file(path) == manifest["source"]["sha256"] else "changed"


# --------------------------------------------------------------------------- display helpers


def decimal_places(frame: pd.DataFrame) -> dict[str, int]:
    """Decimals shown per ``Decimal`` column: the largest scale present, from the exact export text.

    Display only. A table grid prints a Decimal as a bare number and drops trailing zeros
    (``549.10`` becomes ``549.1``); a column format of this many places keeps ``549.10``. Columns
    without any ``Decimal`` value are left out.
    """
    places: dict[str, int] = {}
    for column in frame.columns:
        scales = [-v.as_tuple().exponent for v in frame[column] if isinstance(v, Decimal)]
        if scales:
            places[str(column)] = max(max(scales), 0)
    return places


# --------------------------------------------------------------------------- chart helpers
# Floating point, for plotting only. Exact values stay in the Decimal columns above.


def to_float(series: pd.Series) -> pd.Series:
    """Decimal (or None) column -> float64 (NaN for None). For charts, not for arithmetic."""
    return series.map(lambda v: float("nan") if v is None else float(v)).astype("float64")


def monthly_chart_frame(monthly: pd.DataFrame) -> pd.DataFrame:
    """Month, plot label (partial months are marked) and float gross / cancellation revenue."""
    return pd.DataFrame(
        {
            "month": monthly["month"].astype(str),
            "label": [
                f"{m} (partial)" if p else m
                for m, p in zip(monthly["month"], monthly["is_partial_month"], strict=True)
            ],
            "gross_revenue": to_float(monthly["gross_revenue"]),
            "cancellation_revenue": to_float(monthly["cancellation_revenue"]),
            "is_partial_month": monthly["is_partial_month"].astype(bool),
        }
    )


def _check_n(n: int) -> None:
    if n < 0:
        raise ValueError("n must be >= 0")


def country_chart_frame(countries: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    """The first ``n`` countries (already ordered by revenue) with float revenue."""
    _check_n(n)
    head = countries.head(n)
    return pd.DataFrame(
        {"country": head["country"].astype(str), "gross_revenue": to_float(head["gross_revenue"]),
         "valid_invoices": head["valid_invoices"].astype("int64")}
    ).reset_index(drop=True)


def top_products_chart_frame(
    products: pd.DataFrame, n: int = 10, *, include_alpha_only: bool = True
) -> pd.DataFrame:
    """The ``n`` best revenue ranks, optionally hiding alphabetic-only codes (shown by default;
    ranks are the global ranks either way). The label joins code and description."""
    _check_n(n)
    pool = products if include_alpha_only else products[~products["is_alpha_only_code"]]
    head = pool.sort_values("revenue_rank").head(n)
    desc = head["description"].fillna("(no description)").astype(str)
    return pd.DataFrame(
        {
            "stock_code": head["stock_code"].astype(str),
            "label": head["stock_code"].astype(str) + " " + desc,
            "gross_revenue": to_float(head["gross_revenue"]),
            "valid_units": head["valid_units"].astype("int64"),
            "revenue_rank": head["revenue_rank"].astype("int64"),
            "is_alpha_only_code": head["is_alpha_only_code"].astype(bool),
        }
    ).reset_index(drop=True)


def rfm_score_counts(customers: pd.DataFrame) -> pd.DataFrame:
    """Customers per score 1..5 for R, F and M (zeros included)."""
    scores = pd.RangeIndex(1, 6, name="score")
    return pd.DataFrame(
        {
            col[0].upper(): customers[col].value_counts().reindex(scores, fill_value=0)
            for col in ("r_score", "f_score", "m_score")
        }
    ).astype("int64")


def rfm_rf_matrix(customers: pd.DataFrame) -> pd.DataFrame:
    """Customer counts: rows = R score, columns = F score (all of 1..5 present)."""
    scores = pd.RangeIndex(1, 6)
    table = pd.crosstab(customers["r_score"], customers["f_score"])
    return table.reindex(index=scores, columns=scores, fill_value=0).astype("int64")
