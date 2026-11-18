"""Offline tests of the Hive export comparison utility.

All "Hive exports" below are synthetic files written from the Python reference, so these tests
cover the comparator's logic only. The comparison of real Hive 4.1.0 output is recorded in
docs/hive.md (its evidence files are Git-ignored and not read by the tests).
"""

import csv
import json
from pathlib import Path

import pytest

import retailpulse.dashboard_data as dd
from retailpulse import hive_compare as hcmp
from retailpulse import hive_contract as hc
from retailpulse.analytics.export import EXPORTS, export_reference
from retailpulse.pipeline import main
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe
from retailpulse.preprocessing.outputs import write_outputs
from tests.unit.helpers import make_raw, skip_unless_real_reference

TABLES = list(hcmp.TABLES)
KINDS = dd.KIND_BY_TABLE


@pytest.fixture
def ref_dir(tmp_path):
    rows = [
        ["1", "22423", "REGENCY, TIER", 2, "2010-12-01 09:00:00", 5.00, "00123", "United Kingdom"],
        ["1", "B2", 'FRAME 7" SINGLE', 1, "2010-12-01 09:00:00", 2.50, "00123", "United Kingdom"],
        ["2", "C3", None, 3, "2011-01-05 10:00:00", 1.10, "17850", "NA"],
        ["3", "POST", "POSTAGE", 1, "2011-02-06 10:00:00", 15.00, None, "Unspecified"],
        ["C4", "22423", "REGENCY, TIER", -1, "2011-03-08 10:00:00", 5.00, "00123",
         "United Kingdom"],
    ]
    cfg = CleaningConfig()
    write_outputs(clean_dataframe(make_raw(rows), cfg), tmp_path / "processed",
                  tmp_path / "interim", config=cfg)
    out = tmp_path / "reference"
    export_reference(tmp_path / "processed" / "online_retail_clean.csv", out)
    return out


def load_ref(ref_dir, table):
    with (ref_dir / f"{table}.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    return rows[0], rows[1:]


def write_table(hive_dir, table, header, body, fmt="tsv", raw_lines=None):
    spec = hcmp.FORMATS[fmt]
    path = hive_dir / (table + spec.extension)
    if raw_lines is not None:
        path.write_bytes(("\n".join(raw_lines) + "\n").encode("utf-8"))
    elif fmt == "tsv":
        path.write_text("".join("\t".join(r) + "\n" for r in [header, *body]), encoding="utf-8")
    else:
        with path.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh, lineterminator="\n").writerows([header, *body])
    return path


@pytest.fixture
def hive_dir(ref_dir, tmp_path):
    out = tmp_path / "hive"
    out.mkdir()
    for table in TABLES:
        write_table(out, table, *load_ref(ref_dir, table))
    return out


def edit(hive_dir, ref_dir, table, fn, fmt="tsv"):
    """Rewrite one Hive file from the reference after `fn(header, body) -> (header, body)`."""
    header, body = load_ref(ref_dir, table)
    header, body = fn([*header], [list(r) for r in body])
    return write_table(hive_dir, table, header, body, fmt)


def col(table, name):
    return EXPORTS[table][2].index(name)


def compare(hive_dir, ref_dir, **kw):
    return hcmp.compare_exports(hive_dir, ref_dir, **kw)


def problems(report, table):
    return report["tables"][table]["problems"]


def categories(report, table):
    return set(report["tables"][table]["problem_counts"])


# ----------------------------------------------------------------------- passing cases


@pytest.mark.parametrize("fmt", ["tsv", "csv"])
def test_identical_exports_pass(ref_dir, tmp_path, fmt):
    out = tmp_path / "h"
    out.mkdir()
    for table in TABLES:
        write_table(out, table, *load_ref(ref_dir, table), fmt=fmt)
    report = compare(out, ref_dir, fmt=fmt)
    assert report["status"] == "pass" and report["failed"] == []
    assert {t: r["actual_rows"] for t, r in report["tables"].items()} == {
        "monthly_revenue": 4, "country_sales": 3, "top_products": 4, "customer_rfm": 2}
    assert report["reconciliation"]["status"] == "not_provided"
    # quoted commas and doubled quotes survive both layouts
    assert all(r["problem_counts"] == {} for r in report["tables"].values())


def test_report_records_files_hashes_and_the_format_assumption(hive_dir, ref_dir):
    report = compare(hive_dir, ref_dir)
    for table, info in report["tables"].items():
        assert info["file"] == f"{table}.tsv" and len(info["sha256"]) == 64
        assert info["expected_rows"] == info["actual_rows"]
    assert report["format"]["name"] == "tsv"
    assert "declared" in report["format"]["assumption"]
    assert "not detected" in report["format"]["assumption"]
    assert report["reference"]["source_sha256"] and report["hive_dir"] == str(hive_dir)
    json.dumps(report)  # must be JSON-serialisable (no Decimal objects)


def test_decimals_with_different_trailing_zeros_compare_numerically(hive_dir, ref_dir):
    def strip_zeros(table):
        def fn(header, body):
            for row in body:
                for i, name in enumerate(header):
                    if KINDS[table][name] in ("decimal", "decimal_opt") and "." in row[i]:
                        row[i] = row[i].rstrip("0").rstrip(".")
            return header, body
        return fn

    changed = 0
    for table in TABLES:
        before = (hive_dir / f"{table}.tsv").read_text()
        edit(hive_dir, ref_dir, table, strip_zeros(table))
        changed += before != (hive_dir / f"{table}.tsv").read_text()
    assert changed >= 3  # the files really differ as text
    assert compare(hive_dir, ref_dir)["status"] == "pass"


def test_empty_fields_follow_the_reference_null_contract(hive_dir, ref_dir):
    _, products = load_ref(ref_dir, "top_products")
    _, monthly = load_ref(ref_dir, "monthly_revenue")
    assert any(r[col("top_products", "description")] == "" for r in products)  # a reference NULL
    assert any(r[col("monthly_revenue", "avg_order_value")] == "" for r in monthly)
    assert compare(hive_dir, ref_dir)["status"] == "pass"  # empty == missing on both sides


# ----------------------------------------------------------------------- value mismatches


def first_diff(report, table):
    return next(p for p in problems(report, table) if p["category"] == "value_mismatch")


@pytest.mark.parametrize(("table", "column", "new"), [
    ("monthly_revenue", "gross_revenue", "12.51"),          # money: no tolerance
    ("monthly_revenue", "cancellation_revenue", "-5.001"),  # money: even a tenth of a cent
    ("monthly_revenue", "valid_invoices", "9"),             # integer count
    ("monthly_revenue", "is_partial_month", "true"),        # boolean
    ("country_sales", "valid_units", "999"),
    ("top_products", "revenue_rank", "9"),                  # rank
    ("top_products", "description", "Postage"),             # string: case-sensitive
    ("customer_rfm", "r_score", "5"),
    ("customer_rfm", "monetary", "0.00"),
])
def test_changed_values_fail_with_row_level_detail(hive_dir, ref_dir, table, column, new):
    header, body = load_ref(ref_dir, table)
    i = col(table, column)
    target_row = 1 if len(body) > 1 else 0
    original = body[target_row][i]

    def fn(h, b):
        b[target_row][i] = new
        return h, b

    edit(hive_dir, ref_dir, table, fn)
    report = compare(hive_dir, ref_dir)
    assert report["status"] == "fail" and report["failed"] == [table]
    diff = first_diff(report, table)
    key = body[target_row][header.index(hcmp.TABLES[table][1])]
    assert diff["file"] == f"{table}.tsv" and diff["column"] == column and diff["key"] == key
    assert diff["row"] == target_row + 1 and diff["line"] == target_row + 2
    assert diff["actual"] == new and diff["expected"] is not None
    assert (diff["expected"] == original) or Decimal_equal(diff["expected"], original)
    assert key in diff["message"] and column in diff["message"]
    assert report["tables"][table]["problem_counts"] == {"value_mismatch": 1}


def Decimal_equal(a, b):  # noqa: N802 - tiny helper for textual decimals
    from decimal import Decimal
    return Decimal(a) == Decimal(b)


def test_nulls_printed_as_text_or_zero_are_mismatches(hive_dir, ref_dir):
    d, a = col("top_products", "description"), col("monthly_revenue", "avg_order_value")

    def null_text(h, b):
        for r in b:
            if r[d] == "":
                r[d] = "NULL"
        return h, b

    def zero_for_null(h, b):
        for r in b:
            if r[a] == "":
                r[a] = "0.00"
        return h, b

    edit(hive_dir, ref_dir, "top_products", null_text)
    edit(hive_dir, ref_dir, "monthly_revenue", zero_for_null)
    report = compare(hive_dir, ref_dir)
    assert first_diff(report, "top_products")["expected"] is None
    assert first_diff(report, "top_products")["actual"] == "NULL"
    assert first_diff(report, "monthly_revenue")["expected"] is None
    assert first_diff(report, "monthly_revenue")["actual"] == "0.00"


def test_empty_where_the_reference_has_a_value_is_a_mismatch(hive_dir, ref_dir):
    def blank(h, b):
        b[0][col("monthly_revenue", "avg_order_value")] = ""
        return h, b

    edit(hive_dir, ref_dir, "monthly_revenue", blank)
    diff = first_diff(compare(hive_dir, ref_dir), "monthly_revenue")
    assert diff["actual"] is None and diff["expected"] not in (None, "")


def test_strings_are_not_trimmed_or_case_folded(hive_dir, ref_dir):
    def pad(h, b):
        b[0][col("country_sales", "country")] += " "
        return h, b

    edit(hive_dir, ref_dir, "country_sales", pad)
    report = compare(hive_dir, ref_dir)
    assert {"missing_row", "extra_row"} <= categories(report, "country_sales")  # key differs


# ----------------------------------------------------------------------- rows and order


def test_missing_row(hive_dir, ref_dir):
    header, body = load_ref(ref_dir, "customer_rfm")
    edit(hive_dir, ref_dir, "customer_rfm", lambda h, b: (h, b[:-1]))
    report = compare(hive_dir, ref_dir)
    info = report["tables"]["customer_rfm"]
    assert info["problem_counts"] == {"missing_row": 1, "row_count": 1}
    assert info["actual_rows"] == 1 and info["expected_rows"] == 2
    assert any(p["category"] == "missing_row" and p["key"] == body[-1][0] for p in info["problems"])


def test_extra_row(hive_dir, ref_dir):
    def add(h, b):
        extra = list(b[0])
        extra[0] = "99999"
        return h, [*b, extra]

    edit(hive_dir, ref_dir, "customer_rfm", add)
    info = compare(hive_dir, ref_dir)["tables"]["customer_rfm"]
    assert info["problem_counts"] == {"extra_row": 1, "row_count": 1}
    extra = next(p for p in info["problems"] if p["category"] == "extra_row")
    assert extra["key"] == "99999" and extra["row"] == 3 and extra["line"] == 4


def test_renamed_key_is_one_missing_and_one_extra_row(hive_dir, ref_dir):
    def rename(h, b):
        b[0][0] = "ZZZ"
        return h, b

    edit(hive_dir, ref_dir, "top_products", rename)
    assert compare(hive_dir, ref_dir)["tables"]["top_products"]["problem_counts"] == {
        "extra_row": 1, "missing_row": 1}


def test_row_order_differences_are_detected_not_hidden(hive_dir, ref_dir):
    def swap(h, b):
        b[0], b[1] = b[1], b[0]
        return h, b

    edit(hive_dir, ref_dir, "top_products", swap)
    info = compare(hive_dir, ref_dir)["tables"]["top_products"]
    assert info["status"] == "fail"
    assert info["problem_counts"] == {"row_order": 1}  # values are fine; only the order is wrong
    order = info["problems"][0]
    assert order["line"] == 2 and "expected key" in order["message"]
    assert order["expected"] != order["actual"]


def test_fully_reversed_order_fails(hive_dir, ref_dir):
    edit(hive_dir, ref_dir, "monthly_revenue", lambda h, b: (h, b[::-1]))
    assert categories(compare(hive_dir, ref_dir), "monthly_revenue") == {"row_order"}


def test_duplicate_keys(hive_dir, ref_dir):
    edit(hive_dir, ref_dir, "country_sales", lambda h, b: (h, [*b, list(b[0])]))
    info = compare(hive_dir, ref_dir)["tables"]["country_sales"]
    assert info["problem_counts"] == {"duplicate_key": 1, "row_count": 1}
    dup = next(p for p in info["problems"] if p["category"] == "duplicate_key")
    assert dup["row"] == 4 and "repeats line 2" in dup["message"]


# ----------------------------------------------------------------------- headers


def header_case(hive_dir, ref_dir, fn):
    edit(hive_dir, ref_dir, "customer_rfm", fn)
    report = compare(hive_dir, ref_dir)
    info = report["tables"]["customer_rfm"]
    assert info["status"] == "fail" and set(info["problem_counts"]) == {"header"}
    return info["problems"][0]


def test_missing_column(hive_dir, ref_dir):
    i = col("customer_rfm", "monetary")
    p = header_case(hive_dir, ref_dir, lambda h, b: ([c for j, c in enumerate(h) if j != i],
                    [[v for j, v in enumerate(r) if j != i] for r in b]))
    assert "missing column(s) ['monetary']" in p["message"] and p["line"] == 1


def test_extra_column(hive_dir, ref_dir):
    p = header_case(hive_dir, ref_dir, lambda h, b: ([*h, "surplus"], [[*r, "1"] for r in b]))
    assert "unexpected column(s) ['surplus']" in p["message"]


def test_table_prefixed_header_is_reported_with_what_was_found(hive_dir, ref_dir):
    p = header_case(hive_dir, ref_dir, lambda h, b: ([f"v_customer_rfm.{c}" for c in h], b))
    assert "v_customer_rfm.customer_id" in p["message"] and p["actual"][0].startswith("v_")


def test_reordered_columns(hive_dir, ref_dir):
    p = header_case(hive_dir, ref_dir, lambda h, b: ([h[1], h[0], *h[2:]],
                    [[r[1], r[0], *r[2:]] for r in b]))
    assert "different order" in p["message"]


def test_duplicate_header_names(hive_dir, ref_dir):
    p = header_case(hive_dir, ref_dir, lambda h, b: ([h[0], h[0], *h[2:]], b))
    assert "missing column" in p["message"]


def test_empty_file_and_missing_file(hive_dir, ref_dir):
    (hive_dir / "customer_rfm.tsv").write_bytes(b"")
    (hive_dir / "country_sales.tsv").unlink()
    report = compare(hive_dir, ref_dir)
    assert report["tables"]["customer_rfm"]["problem_counts"] == {"header": 1}
    missing = report["tables"]["country_sales"]
    assert missing["problem_counts"] == {"missing_file": 1}
    assert "country_sales.tsv not found" in missing["problems"][0]["message"]
    assert report["failed"] == ["country_sales", "customer_rfm"]


def test_empty_directory_fails_every_table(tmp_path, ref_dir):
    empty = tmp_path / "none"
    empty.mkdir()
    report = compare(empty, ref_dir)
    assert report["status"] == "fail" and set(report["failed"]) == set(TABLES)


def test_header_only_file_reports_every_row_missing(hive_dir, ref_dir):
    edit(hive_dir, ref_dir, "monthly_revenue", lambda h, b: (h, []))
    counts = compare(hive_dir, ref_dir)["tables"]["monthly_revenue"]["problem_counts"]
    assert counts == {"missing_row": 4, "row_count": 1}


# ----------------------------------------------------------------------- malformed input


def malformed(hive_dir, ref_dir, table, fn):
    edit(hive_dir, ref_dir, table, fn)
    info = compare(hive_dir, ref_dir)["tables"][table]
    assert info["status"] == "fail"
    return info


def test_rows_with_too_few_or_too_many_fields(hive_dir, ref_dir):
    def fn(h, b):
        b[0] = b[0][:-1]
        b[1] = [*b[1], "extra"]
        return h, b

    info = malformed(hive_dir, ref_dir, "customer_rfm", fn)
    assert info["problem_counts"]["field_count"] == 2
    assert {"missing_row"} <= set(info["problem_counts"])  # unusable rows do not count as present
    first = info["problems"][0]
    assert first["category"] == "field_count" and first["line"] == 2
    assert (first["expected"], first["actual"]) == (7, 6)


@pytest.mark.parametrize(("table", "column", "bad", "needle"), [
    ("monthly_revenue", "gross_revenue", "1e5", "plain decimal"),
    ("monthly_revenue", "gross_revenue", "12,50", "plain decimal"),
    ("monthly_revenue", "gross_revenue", "NaN", "plain decimal"),
    ("monthly_revenue", "gross_revenue", " 12.50", "plain decimal"),
    ("monthly_revenue", "gross_revenue", "", "plain decimal"),
    ("monthly_revenue", "valid_invoices", "2.0", "integer"),
    ("monthly_revenue", "valid_invoices", "two", "integer"),
    ("monthly_revenue", "is_partial_month", "TRUE", "'true' or 'false'"),
    ("monthly_revenue", "is_partial_month", "1", "'true' or 'false'"),
    ("monthly_revenue", "month", "2010-13", "YYYY-MM"),
    ("customer_rfm", "customer_id", "", "non-empty"),
])
def test_invalid_values_are_reported_as_malformed(hive_dir, ref_dir, table, column, bad, needle):
    def fn(h, b):
        b[0][col(table, column)] = bad
        return h, b

    info = malformed(hive_dir, ref_dir, table, fn)
    problem = next(p for p in info["problems"] if p["category"] == "malformed_value")
    assert problem["column"] == column and problem["actual"] == bad
    assert needle in problem["message"] and problem["line"] == 2


def test_blank_line_is_reported(hive_dir, ref_dir):
    path = hive_dir / "customer_rfm.tsv"
    lines = path.read_text().splitlines()
    write_table(hive_dir, "customer_rfm", [], [], raw_lines=[lines[0], "", *lines[1:]])
    info = compare(hive_dir, ref_dir)["tables"]["customer_rfm"]
    assert info["problem_counts"] == {"malformed_row": 1}  # data rows are still all matched
    assert info["problems"][0]["line"] == 2 and "blank line" in info["problems"][0]["message"]


def test_non_utf8_file_is_reported(hive_dir, ref_dir):
    (hive_dir / "customer_rfm.tsv").write_bytes(b"customer_id\t\xff\xfe\n")
    info = compare(hive_dir, ref_dir)["tables"]["customer_rfm"]
    assert info["problem_counts"] == {"encoding": 1} and "UTF-8" in info["problems"][0]["message"]


def test_quote_characters_are_ordinary_text_in_tsv(hive_dir, ref_dir):
    text = (hive_dir / "top_products.tsv").read_text()
    assert 'FRAME 7" SINGLE' in text and '"FRAME' not in text  # raw, not CSV-quoted
    assert compare(hive_dir, ref_dir)["status"] == "pass"


# ----------------------------------------------------------------------- reporting limits


def test_details_are_capped_but_counts_are_complete(hive_dir, ref_dir):
    i = col("top_products", "gross_revenue")

    def corrupt(h, b):
        for r in b:
            r[i] = "0.01"
        return h, b

    edit(hive_dir, ref_dir, "top_products", corrupt)
    info = compare(hive_dir, ref_dir, max_details=2)["tables"]["top_products"]
    assert info["problem_counts"] == {"value_mismatch": 4}
    assert len(info["problems"]) == 2 and info["truncated"] is True
    assert compare(hive_dir, ref_dir)["tables"]["top_products"]["truncated"] is False


def test_unknown_format_is_rejected(hive_dir, ref_dir):
    with pytest.raises(ValueError, match="unknown format"):
        compare(hive_dir, ref_dir, fmt="parquet")


def test_missing_or_corrupt_reference_raises_instead_of_comparing(hive_dir, tmp_path):
    with pytest.raises(dd.ReferenceDataError, match="export-reference"):
        compare(hive_dir, tmp_path / "no-reference")


def test_reference_files_are_never_modified(hive_dir, ref_dir):
    before = {p.name: p.read_bytes() for p in ref_dir.iterdir()}
    edit(hive_dir, ref_dir, "monthly_revenue", lambda h, b: (h, b[::-1]))
    assert compare(hive_dir, ref_dir)["status"] == "fail"
    assert {p.name: p.read_bytes() for p in ref_dir.iterdir()} == before


def test_summary_text(hive_dir, ref_dir):
    edit(hive_dir, ref_dir, "customer_rfm", lambda h, b: (h, b[:-1]))
    text = hcmp.render_summary(compare(hive_dir, ref_dir))
    assert "FAIL" in text and "customer_rfm: FAIL" in text and "missing_row x1" in text
    assert "monthly_revenue: PASS (4 rows)" in text and "declared, not detected" in text
    assert "checks: NOT PROVIDED" in text


def test_the_format_is_declared_not_detected_and_the_wording_says_so(hive_dir, ref_dir, tmp_path):
    report = compare(hive_dir, ref_dir)
    text = hcmp.render_summary(report)
    note = report["format"]["assumption"]
    for wording in (note, text):
        assert "assumed, unverified" not in wording and "not been inspected" not in wording
    assert "--format" in note and "not detected" in note and "came from" in note
    assert "format:        tsv (declared, not detected)" in text
    assert set(report["format"]) == {"name", "delimiter", "assumption"}  # schema unchanged
    # Behaviour behind the wording: a perfectly good tsv file is NOT recognised when --format csv
    # is declared (and nothing is auto-detected), so it fails instead of silently passing.
    as_csv = tmp_path / "declared_csv"
    as_csv.mkdir()
    for table in TABLES:
        (as_csv / f"{table}.csv").write_text(
            (hive_dir / f"{table}.tsv").read_text(encoding="utf-8"), encoding="utf-8")
    wrong = compare(as_csv, ref_dir, fmt="csv")
    assert wrong["status"] == "fail" and wrong["format"]["name"] == "csv"
    assert "(declared, not detected)" in hcmp.render_summary(wrong)
    right = tmp_path / "declared_tsv"
    right.mkdir()
    for table in TABLES:
        write_table(right, table, *load_ref(ref_dir, table), fmt="tsv")
    assert compare(right, ref_dir, fmt="tsv")["status"] == "pass"


def test_write_report_is_atomic_json_and_refuses_the_reference_dir(hive_dir, ref_dir, tmp_path):
    report = compare(hive_dir, ref_dir)
    target = tmp_path / "out" / "report.json"
    hcmp.write_report(report, target, reference_dir=ref_dir)
    assert json.loads(target.read_text()) == report and not list(target.parent.glob("*.part"))
    with pytest.raises(ValueError, match="reference directory"):
        hcmp.write_report(report, ref_dir / "report.json", reference_dir=ref_dir)
    assert not (ref_dir / "report.json").exists()


# ----------------------------------------------------------------------- reconciliation file


def checks_file(hive_dir, ref_dir, edit_fn=None, header=("check_name", "actual")):
    expected = hc.expected_values(ref_dir)
    rows = [[k, v] for k, v in expected.items()]
    if edit_fn:
        rows = edit_fn(rows)
    path = hive_dir / "checks.tsv"
    path.write_text("".join("\t".join(r) + "\n" for r in [list(header), *rows]), encoding="utf-8")
    return path


def test_reconciliation_file_is_optional(hive_dir, ref_dir):
    report = compare(hive_dir, ref_dir)
    assert report["reconciliation"]["status"] == "not_provided" and report["status"] == "pass"


def test_matching_reconciliation_passes_numerically(hive_dir, ref_dir):
    def trim(rows):
        return [[k, v.rstrip("0").rstrip(".") if "." in v and k.endswith(
            ("revenue", "total")) else v] for k, v in rows]

    checks_file(hive_dir, ref_dir, trim)
    report = compare(hive_dir, ref_dir)
    assert report["reconciliation"]["status"] == "pass" and report["status"] == "pass"
    assert report["reconciliation"]["rows"] == len(hc.CHECKS)


def test_reconciliation_mismatch_missing_unknown_and_duplicate(hive_dir, ref_dir):
    def damage(rows):
        rows[0][1] = "999999"                      # wrong value
        rows.pop(1)                                # missing check
        rows.append(["surprise", "1"])             # unknown check
        return rows

    checks_file(hive_dir, ref_dir, damage)
    report = compare(hive_dir, ref_dir)
    info = report["reconciliation"]
    assert report["status"] == "fail" and "checks" in report["failed"]
    assert info["problem_counts"] == {"check_mismatch": 3}
    text = " ".join(p["message"] for p in info["problems"])
    assert "Hive returned 999999" in text and "missing from Hive output" in text
    assert "unexpected check in Hive output: surprise" in text

    checks_file(hive_dir, ref_dir, lambda rows: [*rows, rows[0]])
    assert compare(hive_dir, ref_dir)["reconciliation"]["problem_counts"] == {"duplicate_key": 1}


def test_reconciliation_header_and_unparsable_values(hive_dir, ref_dir):
    checks_file(hive_dir, ref_dir, header=("name", "value"))
    assert compare(hive_dir, ref_dir)["reconciliation"]["problem_counts"] == {"header": 1}
    checks_file(hive_dir, ref_dir, lambda rows: [[rows[0][0], "NULL"], *rows[1:]])
    info = compare(hive_dir, ref_dir)["reconciliation"]
    assert "unparsable result 'NULL'" in info["problems"][0]["message"]


# ----------------------------------------------------------------------- Beeline-style regressions
# Regression for the stale data/hive exports: Hive 4.1.0 prints CAST(boolean AS STRING) as
# TRUE / FALSE and the old exports sorted the STRING alias as text. The comparator is strict on
# purpose (docs/hive.md): the exports must lower-case booleans and order numerically.


@pytest.mark.parametrize(("table", "column"), [
    ("monthly_revenue", "is_partial_month"), ("top_products", "is_alpha_only_code")])
@pytest.mark.parametrize("variant", ["TRUE/FALSE", "True/False"])
def test_uppercase_boolean_representation_fails_for_every_row(hive_dir, ref_dir, table, column,
                                                              variant):
    convert = str.upper if variant == "TRUE/FALSE" else str.capitalize

    def fn(h, b):
        for row in b:
            row[col(table, column)] = convert(row[col(table, column)])
        return h, b

    info = malformed(hive_dir, ref_dir, table, fn)
    n = len(load_ref(ref_dir, table)[1])
    assert info["problem_counts"] == {"malformed_value": n}  # one per row, nothing hidden
    assert all(p["column"] == column and "'true' or 'false'" in p["message"]
               for p in info["problems"])


def test_lowercase_booleans_still_pass(hive_dir, ref_dir):
    report = compare(hive_dir, ref_dir)
    assert report["tables"]["monthly_revenue"]["status"] == "pass"
    assert report["tables"]["top_products"]["status"] == "pass"


@pytest.mark.parametrize(("table", "key"), [
    ("country_sales", "country"), ("top_products", "stock_code"), ("customer_rfm", "customer_id")])
def test_wrong_sort_with_correct_values_is_only_a_row_order_failure(hive_dir, ref_dir, table,
                                                                    key):
    # The stale country_sales.tsv has right values in the wrong order (revenue sorted as text,
    # ranks as 1, 10, 100...). Sorting by the key column is a different order from the reference.
    reference = load_ref(ref_dir, table)[1]
    wrong = sorted(reference, key=lambda r: r[col(table, key)])
    if wrong == reference:
        wrong = reference[::-1]
    edit(hive_dir, ref_dir, table, lambda h, b: (h, [list(r) for r in wrong]))
    info = compare(hive_dir, ref_dir)["tables"][table]
    assert info["status"] == "fail" and info["problem_counts"] == {"row_order": 1}


def test_order_check_is_not_skipped_when_other_problems_exist(hive_dir, ref_dir):
    def fn(h, b):
        b = b[::-1]
        b[0][col("monthly_revenue", "is_partial_month")] = "TRUE"
        return h, b

    counts = malformed(hive_dir, ref_dir, "monthly_revenue", fn)["problem_counts"]
    assert counts["malformed_value"] == 1 and counts["row_order"] == 1


@pytest.mark.parametrize("table", TABLES)
def test_each_table_reports_a_missing_column_with_the_header_found(hive_dir, ref_dir, table):
    def fn(h, b):
        i = len(h) - 1
        return h[:i], [r[:i] for r in b]

    info = malformed(hive_dir, ref_dir, table, fn)
    assert info["problem_counts"] == {"header": 1}
    assert info["actual_rows"] is None  # rows are not compared against a wrong header
    assert "missing column(s)" in info["problems"][0]["message"]


def test_empty_data_files_for_every_table(hive_dir, ref_dir):
    for table in TABLES:
        (hive_dir / f"{table}.tsv").write_bytes(b"")
    report = compare(hive_dir, ref_dir)
    assert report["status"] == "fail" and set(report["failed"]) == set(TABLES)
    for table in TABLES:
        assert report["tables"][table]["problem_counts"] == {"header": 1}
        assert "empty" in problems(report, table)[0]["message"]


def test_empty_checks_file_fails_the_run(hive_dir, ref_dir):
    # The stale data/hive/checks.tsv is 0 bytes (left by the failed single-query reconciliation).
    (hive_dir / "checks.tsv").write_bytes(b"")
    report = compare(hive_dir, ref_dir)
    info = report["reconciliation"]
    assert info["status"] == "fail" and report["status"] == "fail"
    assert info["problem_counts"] == {"header": 1} and "empty" in info["problems"][0]["message"]
    assert report["failed"] == ["checks"]  # the four exports themselves still pass


def test_header_only_checks_file_reports_every_check_missing(hive_dir, ref_dir):
    checks_file(hive_dir, ref_dir, lambda rows: [])
    info = compare(hive_dir, ref_dir)["reconciliation"]
    assert info["status"] == "fail"
    assert info["problem_counts"] == {"check_mismatch": len(hc.CHECKS)}


def test_checks_file_missing_a_column(hive_dir, ref_dir):
    (hive_dir / "checks.tsv").write_text("check_name\nraw_rows\n", encoding="utf-8")
    info = compare(hive_dir, ref_dir)["reconciliation"]
    assert info["problem_counts"] == {"header": 1}
    assert "missing column(s) ['actual']" in info["problems"][0]["message"]


# ----------------------------------------------------------------------- CLI


def test_cli_pass_writes_report_and_exits_zero(hive_dir, ref_dir, tmp_path, capsys):
    report_path = tmp_path / "r.json"
    code = main(["hive", "compare", "--hive-dir", str(hive_dir), "--reference-dir", str(ref_dir),
                 "--report", str(report_path)])
    out = capsys.readouterr().out
    assert code == 0 and "PASS" in out and str(report_path) in out
    assert json.loads(report_path.read_text())["status"] == "pass"


def test_cli_fail_exits_nonzero_and_default_report_is_in_the_hive_dir(hive_dir, ref_dir, capsys):
    edit(hive_dir, ref_dir, "monthly_revenue", lambda h, b: (h, b[:-1]))
    code = main(["hive", "compare", "--hive-dir", str(hive_dir), "--reference-dir", str(ref_dir)])
    out = capsys.readouterr().out
    assert code == 1 and "FAIL" in out and "monthly_revenue: FAIL" in out
    report = json.loads((hive_dir / "comparison_report.json").read_text())
    assert report["status"] == "fail" and report["failed"] == ["monthly_revenue"]


def test_cli_csv_format_option(ref_dir, tmp_path, capsys):
    out = tmp_path / "csvhive"
    out.mkdir()
    for table in TABLES:
        write_table(out, table, *load_ref(ref_dir, table), fmt="csv")
    assert main(["hive", "compare", "--hive-dir", str(out), "--reference-dir", str(ref_dir),
                 "--format", "csv"]) == 0
    assert main(["hive", "compare", "--hive-dir", str(out), "--reference-dir", str(ref_dir)]) == 1
    capsys.readouterr()  # the default tsv layout finds no .tsv files


def test_cli_usage_and_reference_errors(hive_dir, ref_dir, tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["hive", "compare", "--format", "xml"])
    assert exc.value.code == 2
    assert main(["hive", "compare", "--hive-dir", str(hive_dir), "--reference-dir",
                 str(tmp_path / "nope")]) == 1
    assert "export-reference" in capsys.readouterr().err
    assert main(["hive", "compare", "--hive-dir", str(hive_dir), "--reference-dir", str(ref_dir),
                 "--max-details", "-1"]) == 1
    assert main(["hive", "compare", "--hive-dir", str(hive_dir), "--reference-dir", str(ref_dir),
                 "--report", str(ref_dir / "report.json")]) == 1
    assert "reference directory" in capsys.readouterr().err
    assert not (ref_dir / "report.json").exists()


def test_cli_help_lists_the_options(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["hive", "compare", "--help"])
    out = capsys.readouterr().out
    assert exc.value.code == 0 and "--hive-dir" in out and "--format" in out


def test_cli_default_directories_come_from_the_data_dir(ref_dir, tmp_path, monkeypatch, capsys):
    base = tmp_path / "data"
    base.mkdir()
    (base / "reference").symlink_to(ref_dir, target_is_directory=True)
    (base / "hive").mkdir()
    for table in TABLES:
        write_table(base / "hive", table, *load_ref(ref_dir, table))
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(base))
    assert hcmp.default_hive_dir() == base / "hive"
    assert main(["hive", "compare"]) == 0
    assert (base / "hive" / "comparison_report.json").exists()
    capsys.readouterr()


def test_expected_filenames():
    assert hcmp.expected_filenames() == {
        "monthly_revenue": "monthly_revenue.tsv", "country_sales": "country_sales.tsv",
        "top_products": "top_products.tsv", "customer_rfm": "customer_rfm.tsv"}
    assert hcmp.expected_filenames("csv")["customer_rfm"] == "customer_rfm.csv"


# ------------------------------------------------------------------ real reference (self-check)


def test_real_reference_written_as_tsv_compares_clean_when_present(tmp_path):
    real = dd.default_reference_dir()
    skip_unless_real_reference(real)
    out = tmp_path / "selfcheck"  # NOT Hive output: the reference re-written in the tsv layout
    out.mkdir()
    for table in TABLES:
        write_table(out, table, *load_ref(real, table))
    before = {p.name: p.read_bytes() for p in Path(real).iterdir()}
    report = compare(out, real)
    assert report["status"] == "pass"
    manifest = dd.load_reference(real).manifest["exports"]
    assert {t: r["actual_rows"] for t, r in report["tables"].items()} == {
        t: manifest[f"{t}.csv"]["rows"] for t in TABLES}
    assert {p.name: p.read_bytes() for p in Path(real).iterdir()} == before


def test_docs_name_the_files_the_format_and_the_verified_comparison():
    text = (dd.project_root() / "docs" / "hive.md").read_text(encoding="utf-8")
    lowered = text.lower()
    for name in [*hcmp.expected_filenames().values(), "checks.tsv"]:
        assert f"`{name}`" in text, name
    for phrase in ("retailpulse hive compare", "--format", "exits", "no tolerance",
                   "4w_comparison_report.json", "defects found by the comparison"):
        assert phrase in lowered, phrase
    for stale in ("no hive output has been compared yet", "never run on hive output"):
        assert stale not in lowered, stale
    for category in ("header", "value_mismatch", "row_order", "missing_row", "check_mismatch"):
        assert f"`{category}`" in text, category
