"""Compare Hive query exports with the verified Python reference exports. Offline only: it reads
files and never talks to Hive.

It has been used on real Hive 4.1.0 output in one local single-node run (docs/hive.md): the four
exports and the joined reconciliation checks passed. A PASS shows agreement with this project's
own reference contract (``hive_contract``), not with an independent external oracle.

INPUT FORMAT (declared, not detected)
    The comparator does not guess the layout of Beeline's output. It takes the format as a
    declared parameter and checks it strictly. The ``tsv`` layout matched Beeline
    ``--outputformat=tsv2`` for the files of that run. The report and summary label the layout
    "declared, not detected": passing ``--format`` does not make the comparator recognise a file's
    structure or vouch for its origin:

    ``tsv`` (default, the format the ``hql/export`` queries are written for): UTF-8, one header
        row, fields separated by a single tab, NO quoting or escaping (a double quote is an
        ordinary character), one record per line.
    ``csv``: UTF-8, one header row, comma separated, RFC 4180 quoting (doubled quotes).

    Files are ``<table><extension>`` in the Hive directory: ``monthly_revenue``, ``country_sales``,
    ``top_products`` and ``customer_rfm``, plus an optional ``checks`` file (columns
    ``check_name`` and ``actual``): the output of the eight ``hql/checks/reconciliation_0N_*.hql``
    batches joined under one header. The original combined ``reconciliation.hql`` could not run.

WHAT IS COMPARED (against ``data/reference``, loaded and verified by ``dashboard_data``)
    * The header must equal the reference header: same names, same order. Prefixed or renamed
      columns are reported with the header that was actually found.
    * Every record must have the header's field count; every cell must parse by its declared type
      (strict plain decimal text, plain integers, ``true`` / ``false``, ``YYYY-MM`` months).
    * Decimals are compared as exact ``Decimal`` values (``12.5`` equals ``12.50``; there is no
      tolerance). Integers, ranks, booleans and strings are compared exactly: strings are
      case-sensitive, never trimmed or normalised. An empty field means missing, as in the
      reference export, so a printed ``NULL`` is a mismatch.
    * Rows are matched by key (month, country, stock_code, customer_id). Missing rows, extra rows,
      duplicate keys, a differing row count and a differing ROW ORDER are each reported. Neither
      side is sorted to hide an ordering defect.

The reference directory is only read.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

import retailpulse.dashboard_data as dd
from retailpulse import hive_contract as hc
from retailpulse.analytics.export import EXPORTS, sha256_file

CHECKS_STEM = "checks"
CHECKS_COLUMNS = ["check_name", "actual"]
DEFAULT_MAX_DETAILS = 50
TABLES = {  # table -> (ReferenceData attribute, key column)
    "monthly_revenue": ("monthly", "month"),
    "country_sales": ("countries", "country"),
    "top_products": ("products", "stock_code"),
    "customer_rfm": ("customers", "customer_id"),
}


@dataclass(frozen=True)
class Format:
    name: str
    delimiter: str
    extension: str
    quoting: int


FORMATS = {
    "tsv": Format("tsv", "\t", ".tsv", csv.QUOTE_NONE),
    "csv": Format("csv", ",", ".csv", csv.QUOTE_MINIMAL),
}


def default_hive_dir() -> Path:
    """``<data dir>/hive``, resolved against the project root like the reference directory."""
    return dd.default_reference_dir().parent / "hive"


def expected_filenames(fmt: str = "tsv") -> dict[str, str]:
    ext = FORMATS[fmt].extension
    return {table: table + ext for table in TABLES}


# --------------------------------------------------------------------------- helpers


def _text(value) -> str | None:
    """JSON-friendly text for a parsed value (None stays None, i.e. a missing value)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _plain(value):
    if value is None or value is pd.NA:
        return None
    return value.item() if hasattr(value, "item") else value


class _Problems:
    """Counts every problem, keeps the first ``limit`` in detail."""

    def __init__(self, limit: int):
        self.limit = limit
        self.counts: Counter[str] = Counter()
        self.details: list[dict] = []

    def add(self, category: str, message: str, **fields) -> None:
        self.counts[category] += 1
        if len(self.details) < self.limit:
            self.details.append({"category": category, "message": message, **fields})

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _read_records(path: Path, fmt: Format) -> tuple[list[tuple[int, list[str]]], str | None]:
    """(line number, fields) for every line, or an error text when the file is not valid UTF-8."""
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        return [], f"not valid UTF-8 ({exc})"
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=fmt.delimiter,
                        quoting=fmt.quoting, strict=False)
    records = []
    try:
        for fields in reader:
            records.append((reader.line_num, fields))
    except csv.Error as exc:
        return records, f"unreadable at line {reader.line_num}: {exc}"
    return records, None


def _check_header(found: list[str], expected: list[str], problems: _Problems, file: str) -> bool:
    if found == expected:
        return True
    missing = [c for c in expected if c not in found]
    extra = [c for c in found if c not in expected]
    if missing or extra:
        detail = []
        if missing:
            detail.append(f"missing column(s) {missing}")
        if extra:
            detail.append(f"unexpected column(s) {extra}")
        why = "; ".join(detail)
    elif len(set(found)) != len(found):
        why = "duplicate column names"
    else:
        why = "columns are in a different order"
    problems.add(
        "header", f"{file}: header does not match the reference ({why}). Found {found}, "
        f"expected {expected}.", file=file, line=1, expected=expected, actual=found,
    )
    return False


def _reference_rows(frame: pd.DataFrame, columns: list[str]) -> list[dict]:
    return [
        {col: _plain(v) for col, v in zip(columns, rec, strict=True)}
        for rec in frame[columns].itertuples(index=False, name=None)
    ]


# --------------------------------------------------------------------------- one table


def _compare_table(table: str, hive_path: Path, fmt: Format, reference: pd.DataFrame,
                   limit: int) -> dict:
    columns = EXPORTS[table][2]
    kinds, key = dd.KIND_BY_TABLE[table], TABLES[table][1]
    file = hive_path.name
    problems = _Problems(limit)
    ref_rows = _reference_rows(reference, columns)
    report = {"file": file, "expected_rows": len(ref_rows), "actual_rows": None, "sha256": None}

    if not hive_path.is_file():
        problems.add("missing_file", f"{file} not found in {hive_path.parent}", file=file)
        return _finish(report, problems)
    report["sha256"] = sha256_file(hive_path)
    records, read_error = _read_records(hive_path, fmt)
    if read_error:
        problems.add("encoding", f"{file}: {read_error}", file=file)
        return _finish(report, problems)
    if not records:
        problems.add("header", f"{file} is empty (no header row)", file=file, line=1)
        return _finish(report, problems)
    if not _check_header(records[0][1], columns, problems, file):
        return _finish(report, problems)

    parsed: list[tuple[int, int, str, dict | None]] = []  # (row, line, key, values or None)
    for row_no, (line, fields) in enumerate(records[1:], start=1):
        if not fields:
            problems.add("malformed_row", f"{file} line {line}: blank line", file=file,
                         row=row_no, line=line)
            continue
        if len(fields) != len(columns):
            problems.add(
                "field_count", f"{file} line {line}: {len(fields)} fields, expected "
                f"{len(columns)}", file=file, row=row_no, line=line,
                expected=len(columns), actual=len(fields),
            )
            continue
        values, bad = {}, False
        for col, raw in zip(columns, fields, strict=True):
            try:
                values[col] = dd._parse_cell(kinds[col], raw)  # same strict rules as the loader
            except ValueError as exc:
                bad = True
                problems.add(
                    "malformed_value", f"{file} line {line}, column '{col}': {exc}",
                    file=file, row=row_no, line=line, column=col, actual=raw,
                )
        raw_key = fields[columns.index(key)]
        parsed.append((row_no, line, raw_key, None if bad else values))
    report["actual_rows"] = len(parsed)

    _compare_rows(file, columns, key, ref_rows, parsed, problems)
    return _finish(report, problems)


def _compare_rows(file: str, columns: list[str], key: str, ref_rows: list[dict],
                  parsed: list[tuple[int, int, str, dict | None]], problems: _Problems) -> None:
    ref_by_key = {r[key]: r for r in ref_rows}
    first_seen: dict[str, tuple[int, int, dict | None]] = {}
    for row_no, line, k, values in parsed:
        if k in first_seen:
            problems.add(
                "duplicate_key", f"{file} line {line}: key {k!r} repeats line "
                f"{first_seen[k][1]}", file=file, row=row_no, line=line, key=k,
            )
        else:
            first_seen[k] = (row_no, line, values)
    if len(parsed) != len(ref_rows):
        problems.add(
            "row_count", f"{file}: {len(parsed)} data rows, reference has {len(ref_rows)}",
            file=file, expected=len(ref_rows), actual=len(parsed),
        )
    for k in (r[key] for r in ref_rows if r[key] not in first_seen):
        problems.add("missing_row", f"{file}: reference row {k!r} is missing", file=file, key=k)
    for k, (row_no, line, _) in first_seen.items():
        if k not in ref_by_key:
            problems.add("extra_row", f"{file} line {line}: key {k!r} is not in the reference",
                         file=file, row=row_no, line=line, key=k)

    ref_order = [r[key] for r in ref_rows if r[key] in first_seen]
    act_order = [k for k in first_seen if k in ref_by_key]
    if ref_order != act_order:
        moved = sum(a != b for a, b in zip(ref_order, act_order, strict=True))
        at = next(i for i, (a, b) in enumerate(zip(ref_order, act_order, strict=True)) if a != b)
        row_no, line, _ = first_seen[act_order[at]]
        problems.add(
            "row_order", f"{file}: row order differs from the reference at {moved} position(s); "
            f"first at line {line}: expected key {ref_order[at]!r}, found {act_order[at]!r}",
            file=file, row=row_no, line=line, expected=ref_order[at], actual=act_order[at],
        )
    for k, (row_no, line, values) in first_seen.items():
        if values is None or k not in ref_by_key:
            continue  # malformed rows are already reported; extra rows have nothing to compare
        for col in columns:
            expected, actual = ref_by_key[k][col], values[col]
            if expected != actual:
                problems.add(
                    "value_mismatch", f"{file} line {line}, key {k!r}, column '{col}': expected "
                    f"{_text(expected)!r}, found {_text(actual)!r}",
                    file=file, row=row_no, line=line, key=k, column=col,
                    expected=_text(expected), actual=_text(actual),
                )


def _finish(report: dict, problems: _Problems) -> dict:
    report.update(
        status="pass" if problems.total == 0 else "fail",
        problem_counts=dict(sorted(problems.counts.items())),
        problems=problems.details,
        truncated=problems.total > len(problems.details),
    )
    return report


# --------------------------------------------------------------------------- reconciliation


def _compare_checks(path: Path, fmt: Format, reference_dir: Path | None, limit: int) -> dict:
    report = {"file": path.name, "status": "not_provided", "problem_counts": {}, "problems": [],
              "truncated": False}
    if not path.is_file():
        return report
    problems = _Problems(limit)
    report["sha256"] = sha256_file(path)
    records, read_error = _read_records(path, fmt)
    actual: dict[str, str] = {}
    if read_error:
        problems.add("encoding", f"{path.name}: {read_error}", file=path.name)
    elif not records or not _check_header(records[0][1], CHECKS_COLUMNS, problems, path.name):
        if not records:
            problems.add("header", f"{path.name} is empty", file=path.name, line=1)
    else:
        for line, fields in records[1:]:
            if len(fields) != 2:
                problems.add("field_count", f"{path.name} line {line}: {len(fields)} fields, "
                             f"expected 2", file=path.name, line=line)
            elif fields[0] in actual:
                problems.add("duplicate_key", f"{path.name} line {line}: check {fields[0]!r} "
                             f"repeats", file=path.name, line=line, key=fields[0])
            else:
                actual[fields[0]] = fields[1]
        if problems.total == 0:
            try:
                expected = hc.expected_values(reference_dir)
            except hc.ContractError as exc:
                problems.add("expectations_unavailable", str(exc), file=path.name)
            else:
                for message in hc.compare(actual, expected):
                    problems.add("check_mismatch", message, file=path.name)
    report["rows"] = len(actual)
    return _finish(report, problems)


# --------------------------------------------------------------------------- public API


def compare_exports(hive_dir: Path | str, reference_dir: Path | str | None = None, *,
                    fmt: str = "tsv", max_details: int = DEFAULT_MAX_DETAILS) -> dict:
    """Compare the four Hive exports (and the optional checks file) with the reference.

    Raises ``dashboard_data.ReferenceDataError`` if the reference itself is missing or fails its
    own verification (then there is nothing trustworthy to compare against).
    """
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}; choose from {sorted(FORMATS)}")
    hive_dir = Path(hive_dir)
    data = dd.load_reference(reference_dir)
    fmt_spec = FORMATS[fmt]
    tables = {}
    for table, (attr, _) in TABLES.items():
        path = hive_dir / (table + fmt_spec.extension)
        tables[table] = _compare_table(table, path, fmt_spec, getattr(data, attr), max_details)
    checks = _compare_checks(hive_dir / (CHECKS_STEM + fmt_spec.extension), fmt_spec,
                             data.directory, max_details)
    failed = [t for t, r in tables.items() if r["status"] != "pass"]
    if checks["status"] == "fail":
        failed.append(CHECKS_STEM)
    return {
        "status": "fail" if failed else "pass",
        "failed": failed,
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "hive_dir": str(hive_dir),
        "reference_dir": str(data.directory),
        "format": {"name": fmt, "delimiter": "tab" if fmt == "tsv" else "comma",
                   "assumption": "declared with --format, not detected from the file; it does not "
                                 "establish where the file came from"},
        "reference": {"generated_at_utc": data.manifest["generated_at_utc"],
                      "source_sha256": data.manifest["source"]["sha256"]},
        "tables": tables,
        "reconciliation": checks,
    }


def render_summary(report: dict) -> str:
    """Concise human-readable summary of a report."""
    lines = [f"Hive export comparison: {report['status'].upper()}",
             f"  hive dir:      {report['hive_dir']}",
             f"  reference dir: {report['reference_dir']}",
             f"  format:        {report['format']['name']} (declared, not detected)"]
    sections = [*report["tables"].items(), (CHECKS_STEM, report["reconciliation"])]
    for name, info in sections:
        status = info["status"].upper().replace("_", " ")
        extra = ""
        if info["status"] == "pass" and name != CHECKS_STEM:
            extra = f" ({info['actual_rows']} rows)"
        counts = ", ".join(f"{c} x{n}" for c, n in info["problem_counts"].items())
        lines.append(f"  {name}: {status}{extra}" + (f" - {counts}" if counts else ""))
        for p in info["problems"][:5]:
            lines.append(f"      {p['message']}")
        more = sum(info["problem_counts"].values()) - min(5, len(info["problems"]))
        if more > 0:
            lines.append(f"      ... {more} more (see the JSON report)")
    return "\n".join(lines)


def write_report(report: dict, path: Path, *, reference_dir: Path | None = None) -> None:
    """Write the JSON report atomically; refuses to write inside the reference directory."""
    path = path.resolve()
    if reference_dir is not None and reference_dir.resolve() in (path, *path.parents):
        raise ValueError(f"refusing to write the report inside the reference directory: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def emit(text: str, *, error: bool = False) -> None:
    print(text, file=sys.stderr if error else sys.stdout)
