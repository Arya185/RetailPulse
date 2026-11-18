import csv
import json
from decimal import Decimal

import pandas as pd
import pytest

from retailpulse.analytics.export import (
    EXPORTS,
    ExportError,
    cell,
    export_reference,
    independent_totals,
    load_clean,
    sha256_file,
)
from retailpulse.pipeline import main
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe
from retailpulse.preprocessing.outputs import write_outputs
from tests.unit.helpers import make_raw

T = "2011-03-01 10:00:00"


@pytest.fixture
def raw_rows():
    return [
        ["1", "A1", "WIDGET", 2, "2010-12-03 09:00:00", 5.00, "00123", "UK"],  # leading zeros
        ["1", "B2", 'RECORD FRAME 7" SINGLE SIZE', 1, "2010-12-03 09:00:00", 2.50, "00123", "UK"],
        ["2", "C3", "AIRLINE LOUNGE,METAL SIGN", 3, "2011-01-05 10:00:00", 1.10, "17850", "France"],
        ["3", "POST", "POSTAGE", 1, "2011-02-06 10:00:00", 15.00, None, "Unspecified"],
        ["4", "D4", "NA", 1, "2011-02-07 10:00:00", 0.10, "17850", "UK"],  # text, not missing
        ["C5", "A1", "WIDGET", -1, "2011-02-08 10:00:00", 5.00, "00123", "UK"],
        ["6", "E5", None, 5, "2011-02-09 10:00:00", 0.00, "17850", "UK"],  # invalid sale
    ]


@pytest.fixture
def processed(tmp_path, raw_rows):
    """A real processed directory (clean CSV + quality report) built by the project's own code."""
    cfg = CleaningConfig()
    result = clean_dataframe(make_raw(raw_rows), cfg)
    out = tmp_path / "processed"
    write_outputs(result, out, tmp_path / "interim", config=cfg, source_file="x.xlsx")
    return out / "online_retail_clean.csv"


def read(path):
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.reader(fh))


def test_exports_manifest_and_files(processed, tmp_path):
    out = tmp_path / "reference"
    m = export_reference(processed, out)
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [*(v[0] for v in EXPORTS.values()), "manifest.json"]
    )
    assert json.loads((out / "manifest.json").read_text()) == m
    assert m["source"]["sha256"] == sha256_file(processed)
    assert m["source"]["rows"] == 7 and m["source"]["quality_report_present"] is True
    assert m["reference_functions"] == {
        "monthly_revenue": "monthly_revenue", "country_sales": "country_sales",
        "top_products": "top_products", "customer_rfm": "customer_rfm"}
    assert all(c["passed"] for c in m["checks"]) and len(m["checks"]) >= 14
    for name, info in m["exports"].items():
        rows = read(out / name)
        assert rows[0] == info["columns"] and len(rows) - 1 == info["rows"]
        assert info["sha256"] == sha256_file(out / name)
    assert {"generated_at_utc", "package_versions"} <= set(m)
    assert m["package_versions"]["pandas"] and m["package_versions"]["python"]


def test_timestamp_only_in_manifest_not_in_tables(processed, tmp_path):
    out = tmp_path / "reference"
    export_reference(processed, out)
    for name in (v[0] for v in EXPORTS.values()):
        assert "generated" not in (out / name).read_text().lower()


def test_decimals_booleans_missing_are_canonical_text(processed, tmp_path):
    out = tmp_path / "reference"
    export_reference(processed, out)
    monthly = {r[0]: dict(zip(read(out / "monthly_revenue.csv")[0], r, strict=True))
               for r in read(out / "monthly_revenue.csv")[1:]}
    assert monthly["2010-12"]["gross_revenue"] == "12.50"  # 2 x 5.00 + 2.50, exact text
    assert monthly["2011-02"]["cancellation_revenue"] == "-5.00"
    assert monthly["2011-02"]["is_partial_month"] == "true"
    assert monthly["2010-12"]["avg_order_value"] == "12.50"
    text = (out / "monthly_revenue.csv").read_text()
    assert "e+" not in text.lower() and "\r" not in text and text.endswith("\n")


def test_empty_average_exported_as_empty_field(tmp_path):
    cfg = CleaningConfig()
    raw = make_raw([["C1", "A", "X", -1, T, 1.0, "1", "UK"], ["2", "A", "X", 1, T, 2.0, "1", "UK"]])
    result = clean_dataframe(raw, cfg)
    write_outputs(result, tmp_path / "p", tmp_path / "i", config=cfg)
    out = tmp_path / "ref"
    export_reference(tmp_path / "p" / "online_retail_clean.csv", out)
    rows = read(out / "monthly_revenue.csv")
    assert rows[0].index("avg_order_value") == 5 and rows[1][5] == "2.00"


def test_quoted_descriptions_round_trip_exactly(processed, tmp_path):
    out = tmp_path / "reference"
    export_reference(processed, out)
    rows = read(out / "top_products.csv")
    desc = {r[0]: r[1] for r in rows[1:]}
    assert desc["C3"] == "AIRLINE LOUNGE,METAL SIGN"
    assert desc["B2"] == 'RECORD FRAME 7" SINGLE SIZE'
    assert desc["D4"] == "NA"  # the text "NA" is not treated as missing


def test_leading_zero_customer_ids_preserved(processed, tmp_path):
    out = tmp_path / "reference"
    export_reference(processed, out)
    ids = [r[0] for r in read(out / "customer_rfm.csv")[1:]]
    assert ids == ["00123", "17850"]


def test_regeneration_is_deterministic(processed, tmp_path):
    m1 = export_reference(processed, tmp_path / "a")
    m2 = export_reference(processed, tmp_path / "b")
    for name in (v[0] for v in EXPORTS.values()):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    strip = lambda m: {k: v for k, v in m.items() if k != "generated_at_utc"}  # noqa: E731
    assert {**strip(m1), "source": {**m1["source"], "path": ""}} == {
        **strip(m2), "source": {**m2["source"], "path": ""}}
    m3 = export_reference(processed, tmp_path / "a")  # overwrite in place: same table bytes
    assert m3["exports"] == m1["exports"]


def test_works_without_quality_report(processed, tmp_path):
    (processed.parent / "quality_report.json").unlink()
    m = export_reference(processed, tmp_path / "ref")
    assert m["source"]["quality_report_present"] is False
    assert all(c["passed"] for c in m["checks"])
    assert not any(c["name"].startswith("quality_report") for c in m["checks"])


def test_failed_validation_writes_nothing(processed, tmp_path):
    report_path = processed.parent / "quality_report.json"
    report = json.loads(report_path.read_text())
    report["valid_sale_revenue"] = 999.99
    report_path.write_text(json.dumps(report))
    out = tmp_path / "ref"
    with pytest.raises(ExportError, match="quality_report_valid_sale_revenue"):
        export_reference(processed, out)
    assert not out.exists()


def test_row_count_mismatch_with_report_is_detected(processed, tmp_path):
    report_path = processed.parent / "quality_report.json"
    report = json.loads(report_path.read_text())
    report["output_rows"] += 1
    report_path.write_text(json.dumps(report))
    with pytest.raises(ExportError, match="quality_report_output_rows"):
        export_reference(processed, tmp_path / "ref")


def test_missing_input(tmp_path):
    with pytest.raises(ExportError, match="data clean"):
        export_reference(tmp_path / "nope.csv", tmp_path / "ref")


def test_independent_totals_match_reference_inputs(processed):
    t = independent_totals(processed)
    assert t == {"rows": 7, "valid_rows": 5, "valid_units": 8, "valid_revenue": Decimal("30.90")}
    # 10.00 + 2.50 (Dec) + 3.30 (Jan) + 15.00 + 0.10 (Feb); the pass uses only csv + Decimal


def test_load_clean_keeps_text_columns_text(processed):
    df = load_clean(processed)
    assert df["customer_id"].dropna().tolist()[0] == "00123"
    assert df["is_valid_sale"].dtype == bool
    assert df["customer_id"].isna().sum() == 1


@pytest.mark.parametrize(
    ("value", "text"),
    [(Decimal("0.30"), "0.30"), (Decimal("-1.25"), "-1.25"), (Decimal("0.00"), "0.00"),
     (Decimal("1E+2"), "100"), (True, "true"), (False, "false"), (None, ""),
     (float("nan"), ""), (pd.NA, ""), (5, "5"), (pd.Series([7]).iloc[0], "7"),
     (pd.Series([True]).iloc[0], "true"), ("a,b", "a,b")],
)
def test_cell_formatting(value, text):
    assert cell(value) == text


def test_cli_success_and_failure(processed, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(tmp_path / "nodata"))
    assert main(["analytics", "export-reference"]) == 1
    assert "data clean" in capsys.readouterr().err
    out = tmp_path / "ref"
    assert main(["analytics", "export-reference", "--input", str(processed),
                 "--output-dir", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "checks:" in printed and "passed" in printed and (out / "manifest.json").exists()


def test_cli_help(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["analytics", "export-reference", "--help"])
    assert exc.value.code == 0 and "usage" in capsys.readouterr().out.lower()


def test_wrong_schema_csv_is_a_clear_error_and_writes_nothing(tmp_path, capsys):
    source = tmp_path / "online_retail_clean.csv"
    source.write_text("a,b\n1,2\n", encoding="utf-8")
    out = tmp_path / "reference"
    assert main(["analytics", "export-reference", "--input", str(source),
                 "--output-dir", str(out)]) == 1
    err = capsys.readouterr().err
    assert "not a cleaned retail CSV" in err and "is_valid_sale" in err
    assert not out.exists()
