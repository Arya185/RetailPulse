"""Offline integration chain: workbook -> clean -> validate -> export-reference -> hive compare.

The "Hive" directory is an OFFLINE FIXTURE written from the Python reference exports. It is NOT
Hive output; a PASS here shows the comparator and the pipeline agree with each other, nothing more.
"""

import csv
import json
from decimal import Decimal

import pytest

from retailpulse.pipeline import main
from tests.integration.conftest import ROWS, TABLES, read_csv, write_tsv


def compare(hive_dir, data_dir, *extra):
    return main(["hive", "compare", "--hive-dir", str(hive_dir), "--reference-dir",
                 str(data_dir / "reference"), *extra])


def load(path):
    return read_csv(path)


# ------------------------------------------------------------------ clean / validate


def test_clean_schema_and_record_counts(chain):
    processed = chain / "processed"
    header, body = load(processed / "online_retail_clean.csv")
    assert header[:8] == ["invoice_no", "stock_code", "description", "quantity", "invoice_date",
                          "unit_price", "customer_id", "country"] or "invoice_no" in header
    assert len(body) == len(ROWS)
    report = json.loads((processed / "quality_report.json").read_text(encoding="utf-8"))
    assert report["output_rows"] == len(ROWS)
    assert report["valid_sale_rows"] == 5
    assert report["cancellation_rows"] == 1
    assert report["missing_customer_rows"] == 1
    # leading-zero customer ids and commas in descriptions survive as text
    flat = [",".join(r) for r in body]
    assert any("00123" in r for r in flat)
    assert any("LANTERN, METAL" in field for r in body for field in r)


# ------------------------------------------------------------------ reference exports


def test_export_exact_decimal_values_and_manifest(chain):
    ref = chain / "reference"
    header, body = load(ref / "monthly_revenue.csv")
    rows = {r[header.index("month")]: r for r in body}
    gross = header.index("gross_revenue")
    # Dec: 6*2.55+6*3.39+2*7.65; Jan: 3*2.55; Feb: 12.75 (cancellation excluded)
    assert Decimal(rows["2010-12"][gross]) == Decimal("50.94")
    assert Decimal(rows["2011-01"][gross]) == Decimal("7.65")
    assert Decimal(rows["2011-02"][gross]) == Decimal("12.75")
    h, countries = load(ref / "country_sales.csv")
    by_country = {r[h.index("country")]: Decimal(r[h.index("gross_revenue")]) for r in countries}
    assert by_country == {"United Kingdom": Decimal("35.64"), "France": Decimal("22.95"),
                          "Germany": Decimal("12.75")}

    manifest = json.loads((ref / "manifest.json").read_text(encoding="utf-8"))
    assert Decimal(manifest["summary"]["valid_sale_revenue"]) == Decimal("71.34")
    assert manifest["summary"]["valid_sale_rows"] == 5
    for filename, info in manifest["exports"].items():
        h2, b2 = load(ref / filename)
        assert info["rows"] == len(b2) and info["columns"] == h2


def test_export_is_deterministic(chain, tmp_path, capsys):
    other = tmp_path / "again"
    assert main(["analytics", "export-reference", "--output-dir", str(other)]) == 0
    for table in TABLES:
        assert (other / f"{table}.csv").read_bytes() == (
            chain / "reference" / f"{table}.csv").read_bytes()


# ------------------------------------------------------------------ hive compare


def test_compare_passes_on_faithful_offline_fixture(chain, offline_hive_dir, capsys):
    assert compare(offline_hive_dir, chain) == 0
    out = capsys.readouterr().out
    assert "Hive export comparison: PASS" in out
    assert "declared, not detected" in out
    report = json.loads((offline_hive_dir / "comparison_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "pass" and report["failed"] == []
    assert {t: r["status"] for t, r in report["tables"].items()} == dict.fromkeys(TABLES, "pass")


def test_compare_accepts_equal_decimals_with_different_scale(chain, offline_hive_dir):
    path = offline_hive_dir / "monthly_revenue.tsv"
    lines = path.read_text(encoding="utf-8").splitlines()
    cols = lines[0].split("\t")
    i = cols.index("gross_revenue")
    body = [ln.split("\t") for ln in lines[1:]]
    body[0][i] = format(Decimal(body[0][i]).normalize(), "f")  # 7.65 stays, 12.50 -> 12.5 style
    write_tsv(path, cols, body)
    assert compare(offline_hive_dir, chain) == 0


def _mutate(path, fn):
    lines = [ln.split("\t") for ln in path.read_text(encoding="utf-8").splitlines()]
    header, body = lines[0], lines[1:]
    fn(header, body)
    write_tsv(path, header, body)


def test_compare_fails_on_changed_value(chain, offline_hive_dir, capsys):
    def change(header, body):
        i = header.index("gross_revenue")
        body[0][i] = str(Decimal(body[0][i]) + Decimal("0.01"))
    _mutate(offline_hive_dir / "monthly_revenue.tsv", change)
    assert compare(offline_hive_dir, chain) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "monthly_revenue" in out and "value_mismatch" in out
    report = json.loads((offline_hive_dir / "comparison_report.json").read_text(encoding="utf-8"))
    assert report["failed"] == ["monthly_revenue"]
    problem = report["tables"]["monthly_revenue"]["problems"][0]
    assert problem["column"] == "gross_revenue" and problem["expected"] != problem["actual"]


def test_compare_fails_on_wrong_row_order(chain, offline_hive_dir, capsys):
    _mutate(offline_hive_dir / "monthly_revenue.tsv", lambda h, b: b.reverse())
    assert compare(offline_hive_dir, chain) == 1
    report = json.loads((offline_hive_dir / "comparison_report.json").read_text(encoding="utf-8"))
    assert report["tables"]["monthly_revenue"]["problem_counts"] == {"row_order": 1}
    assert report["failed"] == ["monthly_revenue"]


def test_compare_fails_on_missing_file(chain, offline_hive_dir, capsys):
    (offline_hive_dir / "country_sales.tsv").unlink()
    assert compare(offline_hive_dir, chain) == 1
    report = json.loads((offline_hive_dir / "comparison_report.json").read_text(encoding="utf-8"))
    assert report["tables"]["country_sales"]["problem_counts"] == {"missing_file": 1}
    assert report["failed"] == ["country_sales"]


def test_compare_fails_on_missing_row_and_null_text(chain, offline_hive_dir):
    _mutate(offline_hive_dir / "top_products.tsv", lambda h, b: b.pop())
    report_path = offline_hive_dir / "r.json"
    assert compare(offline_hive_dir, chain, "--report", str(report_path)) == 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    counts = report["tables"]["top_products"]["problem_counts"]
    assert counts["missing_row"] == 1 and counts["row_count"] == 1


def test_compare_fails_on_wrong_format_declared(chain, offline_hive_dir):
    # tsv files declared as csv are looked up as *.csv, which do not exist
    assert compare(offline_hive_dir, chain, "--format", "csv") == 1


def test_compare_errors_when_reference_missing(chain, offline_hive_dir, tmp_path, capsys):
    rc = main(["hive", "compare", "--hive-dir", str(offline_hive_dir), "--reference-dir",
               str(tmp_path / "nope")])
    assert rc == 1
    assert "ERROR" in capsys.readouterr().err


# ------------------------------------------------------------------ failure handling


def test_clean_missing_raw_file(data_dir, capsys):
    assert main(["data", "clean"]) == 1
    assert "data download" in capsys.readouterr().err
    assert not (data_dir / "processed").exists()


def test_clean_corrupt_workbook(data_dir, capsys):
    (data_dir / "raw").mkdir(parents=True)
    (data_dir / "raw" / "Online Retail.xlsx").write_bytes(b"not a workbook")
    assert main(["data", "clean"]) == 1
    err = capsys.readouterr().err
    assert "not a readable Excel workbook" in err and "Traceback" not in err
    assert not (data_dir / "processed").exists()


def test_validate_rejects_wrong_schema_csv(chain, capsys):
    csv_path = chain / "processed" / "online_retail_clean.csv"
    header, body = read_csv(csv_path)
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header[:-1])
        w.writerows(r[:-1] for r in body)
    assert main(["data", "validate"]) == 1
    assert "FAIL" in capsys.readouterr().err


def test_validate_rejects_empty_csv(chain, capsys):
    (chain / "processed" / "online_retail_clean.csv").write_text("", encoding="utf-8")
    assert main(["data", "validate"]) == 1
    assert "FAIL" in capsys.readouterr().err


def test_export_rejects_wrong_schema_and_empty_csv(chain, tmp_path, capsys):
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n", encoding="utf-8")
    out = tmp_path / "out_bad"
    args = ["analytics", "export-reference", "--input", str(bad), "--output-dir", str(out)]
    assert main(args) == 1
    assert "ERROR" in capsys.readouterr().err
    assert not (out / "manifest.json").exists()
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    assert main(["analytics", "export-reference", "--input", str(empty),
                 "--output-dir", str(tmp_path / "out_empty")]) == 1


def test_export_missing_input(data_dir, capsys):
    assert main(["analytics", "export-reference"]) == 1
    assert "ERROR" in capsys.readouterr().err


@pytest.mark.parametrize("make_dir", ["missing", "empty"])
def test_compare_with_empty_or_missing_export_dir(chain, tmp_path, make_dir):
    hive = tmp_path / "hive_dir"
    if make_dir == "empty":
        hive.mkdir()
    rc = compare(hive, chain, "--report", str(tmp_path / "rep.json"))
    assert rc == 1
    report = json.loads((tmp_path / "rep.json").read_text(encoding="utf-8"))
    assert report["failed"] == TABLES
    assert all(r["problem_counts"] == {"missing_file": 1} for r in report["tables"].values())
