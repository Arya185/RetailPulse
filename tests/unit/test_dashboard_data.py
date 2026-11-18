import json
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from retailpulse import dashboard_data as dd
from retailpulse.analytics.export import EXPORTS, export_reference, sha256_file
from retailpulse.dashboard_data import ReferenceDataError, load_reference
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe
from retailpulse.preprocessing.outputs import write_outputs
from tests.unit.helpers import make_raw, missing_reference_files, skip_reason

D = Decimal
REAL = dd.project_root() / "data" / "reference"
HINT = "retailpulse analytics export-reference"


@pytest.fixture
def ref_dir(tmp_path):
    """A real, valid reference directory built by the project's own cleaning + export code."""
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


def edit_manifest(ref, fn):
    path = ref / "manifest.json"
    m = json.loads(path.read_text())
    fn(m)
    path.write_text(json.dumps(m))


def rewrite(ref, filename, transform):
    """Change an export file and keep the manifest hash right, to isolate one failure."""
    path = ref / filename
    path.write_bytes(transform(path.read_text(encoding="utf-8")).encode("utf-8"))
    edit_manifest(ref, lambda m: m["exports"][filename].__setitem__("sha256", sha256_file(path)))


# ----------------------------------------------------------------------- real exports


@pytest.mark.skipif(bool(missing_reference_files(REAL)), reason=skip_reason(REAL))
def test_real_exports_load_unchanged_and_reconcile(monkeypatch, tmp_path):
    names = [REAL / "manifest.json", *(REAL / v[0] for v in EXPORTS.values())]
    before = {p.name: p.read_bytes() for p in names}
    monkeypatch.chdir(tmp_path)  # the default location must not depend on the cwd
    data = load_reference()
    assert data.directory == REAL
    info = data.manifest["exports"]
    assert len(data.monthly) == info["monthly_revenue.csv"]["rows"]
    assert len(data.countries) == info["country_sales.csv"]["rows"]
    assert len(data.products) == info["top_products.csv"]["rows"]
    assert len(data.customers) == info["customer_rfm.csv"]["rows"]
    total = D(data.manifest["summary"]["valid_sale_revenue"])
    assert data.monthly["gross_revenue"].sum() == total
    assert data.derived.valid_sale_revenue == total
    assert data.derived.known_customer_revenue + data.derived.unattributed_revenue == total
    assert data.derived.unattributed_revenue > 0
    assert data.customers["monetary"].sum() == data.derived.known_customer_revenue
    assert data.products["stock_code"].dtype == "string"
    assert {p.name: p.read_bytes() for p in names} == before  # read-only


# ----------------------------------------------------------------------- synthetic load


def test_synthetic_load_types_and_values(ref_dir):
    data = load_reference(ref_dir)
    assert data.directory == ref_dir
    assert len(data.monthly) == 4 and len(data.countries) == 3
    assert len(data.products) == 4 and len(data.customers) == 2
    m = data.monthly.set_index("month")
    assert m.loc["2010-12", "gross_revenue"] == D("12.50")
    assert str(m.loc["2010-12", "gross_revenue"]) == "12.50"  # scale kept, not rounded
    assert isinstance(m.loc["2010-12", "gross_revenue"], Decimal)
    assert m.loc["2011-03", "cancellation_revenue"] == D("-5.00")
    assert m["valid_invoices"].dtype == "int64" and m["is_partial_month"].dtype == "bool"
    assert bool(m.loc["2011-03", "is_partial_month"]) is True
    assert bool(m.loc["2010-12", "is_partial_month"]) is False
    assert m.loc["2011-03", "avg_order_value"] is None  # empty field -> None, not 0 or NaN


def test_identifiers_and_text_preserved_as_strings(ref_dir):
    data = load_reference(ref_dir)
    assert data.customers["customer_id"].dtype == "string"
    assert data.customers["customer_id"].tolist() == ["00123", "17850"]  # leading zeros kept
    assert data.products["stock_code"].dtype == "string"
    products = data.products.set_index("stock_code")
    assert "22423" in products.index  # numeric-looking code is still text
    assert products.loc["22423", "description"] == "REGENCY, TIER"
    assert products.loc["B2", "description"] == 'FRAME 7" SINGLE'
    assert pd.isna(products.loc["C3", "description"])  # empty field -> missing
    assert "NA" in data.countries["country"].tolist()  # the text "NA" is a country, not missing


def test_exact_money_and_derived_reconciliation(ref_dir):
    data = load_reference(ref_dir)
    assert data.derived.valid_sale_revenue == D("30.80")  # from the manifest summary
    assert data.derived.known_customer_revenue == D("15.80")  # 12.50 + 3.30
    assert data.derived.unattributed_revenue == D("15.00")  # derived: the POST sale, no customer
    assert "Derived" in data.derived.note
    assert data.countries["gross_revenue"].sum() == D("30.80")
    assert data.products["gross_revenue"].sum() == D("30.80")
    assert not any(isinstance(v, float) for v in data.monthly["gross_revenue"])


def test_load_does_not_modify_files(ref_dir):
    before = {p.name: p.read_bytes() for p in ref_dir.iterdir()}
    load_reference(ref_dir)
    assert {p.name: p.read_bytes() for p in ref_dir.iterdir()} == before


# ----------------------------------------------------------------------- missing / malformed


def test_missing_directory_and_manifest_point_to_the_export_command(tmp_path):
    for target in (tmp_path / "absent", tmp_path):
        with pytest.raises(ReferenceDataError, match=HINT):
            load_reference(target)


def test_missing_export_file_is_named(ref_dir):
    (ref_dir / "country_sales.csv").unlink()
    with pytest.raises(ReferenceDataError, match="country_sales.csv") as exc:
        load_reference(ref_dir)
    assert HINT in str(exc.value)


def test_malformed_manifest_json(ref_dir):
    (ref_dir / "manifest.json").write_text("{not json")
    with pytest.raises(ReferenceDataError, match="not valid JSON"):
        load_reference(ref_dir)


def test_manifest_wrong_type(ref_dir):
    (ref_dir / "manifest.json").write_text("[1, 2]")
    with pytest.raises(ReferenceDataError, match="JSON object"):
        load_reference(ref_dir)


@pytest.mark.parametrize("key", ["exports", "source", "summary", "checks", "generated_at_utc"])
def test_manifest_missing_key(ref_dir, key):
    edit_manifest(ref_dir, lambda m: m.pop(key))
    with pytest.raises(ReferenceDataError, match=key):
        load_reference(ref_dir)


def test_manifest_missing_summary_field(ref_dir):
    edit_manifest(ref_dir, lambda m: m["summary"].pop("valid_sale_revenue"))
    with pytest.raises(ReferenceDataError, match="valid_sale_revenue"):
        load_reference(ref_dir)


def test_manifest_with_failed_check_is_rejected(ref_dir):
    edit_manifest(ref_dir, lambda m: m["checks"][0].__setitem__("passed", False))
    with pytest.raises(ReferenceDataError, match="failed validation check"):
        load_reference(ref_dir)


def test_manifest_without_entry_for_a_file(ref_dir):
    edit_manifest(ref_dir, lambda m: m["exports"].pop("top_products.csv"))
    with pytest.raises(ReferenceDataError, match="top_products.csv"):
        load_reference(ref_dir)


def test_manifest_columns_must_match_expected(ref_dir):
    edit_manifest(ref_dir, lambda m: m["exports"]["customer_rfm.csv"]["columns"].reverse())
    with pytest.raises(ReferenceDataError, match="manifest columns"):
        load_reference(ref_dir)


# ----------------------------------------------------------------------- integrity checks


def test_sha256_mismatch_detected_before_parsing(ref_dir):
    path = ref_dir / "monthly_revenue.csv"
    path.write_text(path.read_text().replace("12.50", "12.51", 1))
    with pytest.raises(ReferenceDataError, match="checksum mismatch for monthly_revenue.csv"):
        load_reference(ref_dir)


def test_row_count_mismatch(ref_dir):
    edit_manifest(ref_dir, lambda m: m["exports"]["country_sales.csv"].__setitem__("rows", 99))
    with pytest.raises(ReferenceDataError, match=r"country_sales.csv: 3 data rows.*says 99"):
        load_reference(ref_dir)


def test_missing_required_column(ref_dir):
    rewrite(ref_dir, "customer_rfm.csv", lambda t: t.replace(",m_score", "", 1))
    with pytest.raises(ReferenceDataError, match=r"customer_rfm.csv: header .* does not match"):
        load_reference(ref_dir)


def test_reordered_columns_rejected(ref_dir):
    rewrite(ref_dir, "customer_rfm.csv",
            lambda t: t.replace("r_score,f_score", "f_score,r_score", 1))
    with pytest.raises(ReferenceDataError, match="header"):
        load_reference(ref_dir)


def test_row_with_wrong_field_count(ref_dir):
    rewrite(ref_dir, "customer_rfm.csv", lambda t: t.replace("00123,", "00123,,", 1))
    with pytest.raises(ReferenceDataError, match=r"line \d+: \d+ fields, expected 7"):
        load_reference(ref_dir)


def test_revenue_inconsistent_with_manifest_total(ref_dir):
    rewrite(ref_dir, "monthly_revenue.csv", lambda t: t.replace("12.50", "12.51", 1))
    with pytest.raises(ReferenceDataError, match="monthly revenue .* does not equal"):
        load_reference(ref_dir)


def test_customer_total_above_valid_revenue_rejected(ref_dir):
    rewrite(ref_dir, "customer_rfm.csv", lambda t: t.replace("12.50", "9912.50", 1))
    with pytest.raises(ReferenceDataError, match="exceeds valid-sale revenue"):
        load_reference(ref_dir)


# ----------------------------------------------------------------------- strict parsing


@pytest.mark.parametrize("bad", ["True", "TRUE", "1", "yes", "", " true"])
def test_strict_boolean_parsing_rejects(ref_dir, bad):
    rewrite(ref_dir, "monthly_revenue.csv", lambda t: t.replace(",false", f",{bad}", 1))
    with pytest.raises(ReferenceDataError, match=r"column 'is_partial_month'.*true"):
        load_reference(ref_dir)


@pytest.mark.parametrize("bad", ["1.25E+1", " 12.50", "NaN", "12.", ".5", "1e2", "--1"])
def test_invalid_decimal_text_rejected(ref_dir, bad):
    rewrite(ref_dir, "monthly_revenue.csv", lambda t: t.replace("12.50", bad, 1))
    with pytest.raises(ReferenceDataError, match=r"column 'gross_revenue'.*plain decimal"):
        load_reference(ref_dir)


@pytest.mark.parametrize("bad", ["2.0", " 2", "two", "", "1e3"])
def test_invalid_integer_text_rejected(ref_dir, bad):
    rewrite(ref_dir, "customer_rfm.csv", lambda t: t.replace(",1,12.50", f",{bad},12.50", 1))
    with pytest.raises(ReferenceDataError, match=r"column 'frequency'.*integer"):
        load_reference(ref_dir)


def test_required_string_cannot_be_empty(ref_dir):
    rewrite(ref_dir, "customer_rfm.csv", lambda t: t.replace("00123,", ",", 1))
    with pytest.raises(ReferenceDataError, match=r"column 'customer_id'.*non-empty"):
        load_reference(ref_dir)


def test_month_format_enforced(ref_dir):
    rewrite(ref_dir, "monthly_revenue.csv", lambda t: t.replace("2010-12", "2010-13", 1))
    with pytest.raises(ReferenceDataError, match=r"column 'month'.*YYYY-MM"):
        load_reference(ref_dir)


@pytest.mark.parametrize(("fn", "raw", "ok"), [
    (dd.parse_decimal, "0.30", D("0.30")), (dd.parse_decimal, "-5.00", D("-5.00")),
    (dd.parse_decimal, "100", D("100")), (dd.parse_int, "-7", -7), (dd.parse_int, "0", 0),
    (dd.parse_bool, "true", True), (dd.parse_bool, "false", False)])
def test_parsers_accept_canonical_text(fn, raw, ok):
    got = fn(raw)
    assert got == ok and type(got) is type(ok)


def test_parsed_decimal_keeps_scale():
    assert str(dd.parse_decimal("0.30")) == "0.30" and str(dd.parse_decimal("5.0")) == "5.0"


# ----------------------------------------------------------------------- paths & source


def test_default_reference_dir_is_independent_of_cwd(monkeypatch, tmp_path):
    root = dd.project_root()
    assert (root / "pyproject.toml").is_file()
    monkeypatch.chdir(tmp_path)
    assert dd.default_reference_dir({}) == root / "data" / "reference"
    other = dd.default_reference_dir({"RETAILPULSE_DATA_DIR": "other"})
    assert other == root / "other" / "reference"
    absolute = tmp_path / "abs"
    given = dd.default_reference_dir({"RETAILPULSE_DATA_DIR": str(absolute)})
    assert given == absolute / "reference"


def test_source_status(ref_dir, tmp_path):
    manifest = json.loads((ref_dir / "manifest.json").read_text())
    assert dd.source_status(manifest) == "matches"
    source = Path(manifest["source"]["path"])
    original = source.read_bytes()
    source.write_bytes(original + b"x")
    assert dd.source_status(manifest) == "changed"
    source.unlink()
    assert dd.source_status(manifest) == "unavailable"
    rel = {**manifest, "source": {**manifest["source"], "path": "sub/clean.csv"}}
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "clean.csv").write_bytes(original)
    assert dd.source_status(rel, root=tmp_path) == "matches"  # relative -> resolved vs root


def test_every_export_column_has_a_parser_kind():
    for key, (_, _, columns) in EXPORTS.items():
        assert list(dd.KIND_BY_TABLE[key]) == columns


# ----------------------------------------------------------------------- chart helpers


def test_to_float_and_dtypes():
    s = pd.Series([D("0.30"), None, D("-2.50")], dtype=object)
    out = dd.to_float(s)
    assert out.dtype == "float64" and out.iloc[0] == 0.3 and out.iloc[2] == -2.5
    assert pd.isna(out.iloc[1])


def test_monthly_chart_frame_marks_partial_month(ref_dir):
    frame = dd.monthly_chart_frame(load_reference(ref_dir).monthly)
    assert frame["label"].tolist() == ["2010-12", "2011-01", "2011-02", "2011-03 (partial)"]
    assert frame["gross_revenue"].dtype == "float64"
    assert frame["gross_revenue"].iloc[0] == 12.5 and frame["cancellation_revenue"].iloc[3] == -5.0
    assert frame["is_partial_month"].tolist() == [False, False, False, True]


def test_top_products_chart_frame(ref_dir):
    products = load_reference(ref_dir).products
    top = dd.top_products_chart_frame(products, n=2)
    assert top["stock_code"].tolist() == ["POST", "22423"]  # by revenue rank
    assert top["gross_revenue"].tolist() == [15.0, 10.0]
    hidden = dd.top_products_chart_frame(products, n=2, include_alpha_only=False)
    assert hidden["stock_code"].tolist() == ["22423", "C3"]
    assert hidden["revenue_rank"].tolist() == [2, 3]  # global ranks are kept
    everything = dd.top_products_chart_frame(products, n=10)
    assert len(everything) == 4 and "C3 (no description)" in everything["label"].tolist()
    assert dd.top_products_chart_frame(products, n=0).empty


def test_country_chart_frame(ref_dir):
    countries = load_reference(ref_dir).countries
    top = dd.country_chart_frame(countries, n=2)
    assert top["country"].tolist() == ["Unspecified", "United Kingdom"]
    assert top["gross_revenue"].dtype == "float64"
    assert len(dd.country_chart_frame(countries, n=50)) == 3


def test_rfm_score_counts_and_matrix(ref_dir):
    customers = load_reference(ref_dir).customers
    counts = dd.rfm_score_counts(customers)
    assert list(counts.index) == [1, 2, 3, 4, 5] and list(counts.columns) == ["R", "F", "M"]
    assert counts.sum().tolist() == [2, 2, 2]
    matrix = dd.rfm_rf_matrix(customers)
    assert matrix.shape == (5, 5) and int(matrix.to_numpy().sum()) == 2


def test_chart_helpers_reject_negative_n(ref_dir):
    data = load_reference(ref_dir)
    with pytest.raises(ValueError, match="n must be"):
        dd.country_chart_frame(data.countries, n=-1)
    with pytest.raises(ValueError, match="n must be"):
        dd.top_products_chart_frame(data.products, n=-1)


def test_chart_helpers_on_empty_frames(ref_dir):
    data = load_reference(ref_dir)
    assert dd.monthly_chart_frame(data.monthly.iloc[0:0]).empty
    assert dd.rfm_score_counts(data.customers.iloc[0:0]).to_numpy().sum() == 0
    assert dd.rfm_rf_matrix(data.customers.iloc[0:0]).to_numpy().sum() == 0


# ----------------------------------------------------------------------- display helpers


def test_decimal_places_follow_the_exact_scale_of_each_decimal_column():
    frame = pd.DataFrame({
        "money": pd.Series([Decimal("549.10"), Decimal("-54330.80"), Decimal("12")],
                           dtype="object"),
        "share": pd.Series([Decimal("84.5700"), Decimal("2.6850"), None], dtype="object"),
        "round": pd.Series([Decimal("5E+2"), Decimal("100"), Decimal("7")], dtype="object"),
        "count": pd.Series([1, 2, 3], dtype="int64"),
        "text": pd.Series(["a", "b", None], dtype="object"),
        "empty": pd.Series([None, None, None], dtype="object"),
    })
    # mixed scales use the largest ("12" and "549.10" -> 2); None, ints and text are not decimals
    assert dd.decimal_places(frame) == {"money": 2, "share": 4, "round": 0}


def test_decimal_places_cover_every_real_decimal_column_of_the_exports(ref_dir):
    data = load_reference(ref_dir)
    assert dd.decimal_places(data.monthly) == {
        "gross_revenue": 2, "avg_order_value": 2, "cancellation_revenue": 2,
        "gross_plus_cancellations": 2}
    assert dd.decimal_places(data.countries) == {"gross_revenue": 2, "revenue_share_pct": 4}
    assert dd.decimal_places(data.products) == {"gross_revenue": 2}
    assert dd.decimal_places(data.customers) == {"monetary": 2}
    before = data.monthly.copy()
    dd.decimal_places(data.monthly)
    assert data.monthly.equals(before)  # a read-only helper
