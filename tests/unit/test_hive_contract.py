"""Offline tests of the expected-value provider for the Hive checks. No Hive is involved."""

import re
from decimal import Decimal

import pytest

import retailpulse.dashboard_data as dd
from retailpulse import hive_contract as hc
from retailpulse.analytics.export import export_reference
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe
from retailpulse.preprocessing.outputs import write_outputs
from tests.unit.helpers import make_raw


@pytest.fixture
def ref_dir(tmp_path):
    """Synthetic cleaned data, quality report and verified reference exports."""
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


def test_expected_values_cover_every_check_and_match_the_synthetic_data(ref_dir):
    expected = hc.expected_values(ref_dir)
    assert set(expected) == {spec.name for spec in hc.CHECKS}
    assert all(isinstance(v, str) for v in expected.values())
    # Hand-derived from the 5 synthetic rows above (4 valid sales: 10.00 + 2.50 + 3.30 + 15.00).
    assert expected["raw_rows"] == expected["transaction_rows"] == "5"
    assert expected["valid_sale_rows"] == "4" and expected["valid_units"] == "7"
    assert Decimal(expected["valid_sale_revenue"]) == Decimal("30.80")
    assert expected["cancellation_rows"] == "1" and expected["negative_quantity_rows"] == "1"
    assert expected["adjustment_rows"] == "0" and expected["nonpositive_price_rows"] == "0"
    assert expected["missing_description_rows"] == "1" and expected["missing_customer_rows"] == "1"
    assert expected["description_rows_with_comma"] == "2"  # 'REGENCY, TIER' twice
    assert expected["description_rows_with_quote"] == "1"
    assert expected["monthly_rows"] == "4" and expected["country_rows"] == "3"
    assert expected["product_rows"] == "4" and expected["rfm_customers"] == "2"
    assert expected["rfm_snapshot"] == "2011-02-07"  # latest valid sale 2011-02-06, plus a day
    assert Decimal(expected["rfm_monetary_total"]) == Decimal("15.80")
    assert Decimal(expected["unattributed_revenue"]) == Decimal("15.00")
    for zero in ("unparsed_numeric_or_date_rows", "unparsed_boolean_rows",
                 "valid_sale_rows_without_stock_code"):
        assert expected[zero] == "0"


def test_expected_values_come_from_the_files_not_from_constants(ref_dir):
    first = hc.expected_values(ref_dir)
    manifest = ref_dir / "manifest.json"
    changed = manifest.read_text().replace('"valid_sale_rows": 4', '"valid_sale_rows": 4')
    manifest.write_text(changed)  # no-op edit keeps the manifest valid
    assert hc.expected_values(ref_dir) == first
    report = ref_dir.parent / "processed" / "quality_report.json"
    text = report.read_text().replace('"cancellation_rows": 1', '"cancellation_rows": 7')
    report.write_text(text)
    assert hc.expected_values(ref_dir)["cancellation_rows"] == "7"  # read at call time


def test_totals_derive_from_the_verified_manifest(ref_dir):
    data = dd.load_reference(ref_dir)
    expected = hc.expected_values(ref_dir)
    for name in ("valid_sale_revenue", "monthly_gross_total", "country_gross_total",
                 "product_gross_total"):
        assert Decimal(expected[name]) == data.derived.valid_sale_revenue
    assert Decimal(expected["rfm_monetary_total"]) + Decimal(expected["unattributed_revenue"]) \
        == data.derived.valid_sale_revenue


def test_compare_accepts_a_perfect_match_and_numeric_equivalents(ref_dir):
    expected = hc.expected_values(ref_dir)
    assert hc.compare(dict(expected), expected) == []
    actual = dict(expected)
    actual["valid_sale_revenue"] = "30.8"  # Hive may print fewer trailing zeros
    actual["raw_rows"] = " 5 "
    assert hc.compare(actual, expected) == []


def test_compare_reports_every_kind_of_problem(ref_dir):
    expected = hc.expected_values(ref_dir)
    actual = dict(expected)
    actual["valid_sale_rows"] = "5"
    actual["valid_sale_revenue"] = "30.81"
    actual["rfm_snapshot"] = "2011-02-08"
    actual["monthly_rows"] = "NULL"
    del actual["country_rows"]
    actual["surprise_check"] = "1"
    problems = "\n".join(hc.compare(actual, expected))
    assert "valid_sale_rows: Hive returned 5, expected 4" in problems
    assert "valid_sale_revenue: Hive returned 30.81" in problems
    assert "rfm_snapshot: Hive returned 2011-02-08" in problems
    assert "monthly_rows: unparsable result 'NULL'" in problems
    assert "country_rows: missing from Hive output" in problems
    assert "unexpected check in Hive output: surprise_check" in problems
    assert len(hc.compare(actual, expected)) == 6


def test_missing_sources_give_actionable_errors(ref_dir, tmp_path):
    with pytest.raises(hc.ContractError, match="export-reference"):
        hc.expected_values(tmp_path / "absent")
    (ref_dir.parent / "processed" / "quality_report.json").unlink()
    with pytest.raises(hc.ContractError, match="data clean"):
        hc.expected_values(ref_dir)


def test_csv_text_facts_use_the_csv_text_only(ref_dir):
    path = ref_dir.parent / "processed" / "online_retail_clean.csv"
    assert hc.csv_text_facts(path) == {"description_rows_with_comma": 2,
                                       "description_rows_with_quote": 1}


def test_real_project_expectations_load_when_the_files_exist():
    real = dd.default_reference_dir()
    if not (real / "manifest.json").exists():
        pytest.skip("real exports not generated")
    try:
        expected = hc.expected_values(real)
    except hc.ContractError as exc:
        pytest.skip(str(exc))
    assert set(expected) == {spec.name for spec in hc.CHECKS}
    assert hc.compare(dict(expected), expected) == []


# ----------------------------------------------------------------- checks file and docstrings


def test_checks_file_is_the_original_combined_query_that_defines_every_check():
    """CHECKS_FILE is the canonical definition of the 27 checks (not what is executed): it must
    exist, hold every contract check, and sit next to the eight batch files that run them."""
    assert hc.CHECKS_FILE.name == "reconciliation.hql" and hc.CHECKS_FILE.is_file()
    sql = "\n".join(
        line for line in hc.CHECKS_FILE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--"))
    names = re.findall(r"SELECT\s+'(\w+)'", sql)
    assert sorted(names) == sorted(spec.name for spec in hc.CHECKS) and len(names) == 27
    batches = sorted(hc.CHECKS_FILE.parent.glob("reconciliation_0*.hql"))
    assert len(batches) == 8 and batches[0].name.startswith("reconciliation_01_")


def test_module_docstrings_describe_the_verified_state_not_a_never_run_one():
    from retailpulse import hive_compare as hcmp

    for module in (hc, hcmp):
        text = re.sub(r"\s+", " ", module.__doc__.lower())
        for stale in ("has not been executed", "no hive output has been", "future beeline run",
                      "once a cluster exists"):
            assert stale not in text, (module.__name__, stale)
        assert "reconciliation_0" in text and "independent external oracle" in text, module
