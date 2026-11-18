import json
import logging
import tomllib
from decimal import Decimal
from pathlib import Path

import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

import retailpulse.dashboard_data as dd  # noqa: E402
from retailpulse.analytics.export import export_reference  # noqa: E402
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe  # noqa: E402
from retailpulse.preprocessing.outputs import write_outputs  # noqa: E402
from tests.unit.helpers import make_raw, skip_unless_real_reference  # noqa: E402

APP = Path(__file__).resolve().parents[2] / "dashboard" / "app.py"
TABS = ["Overview", "Monthly", "Countries", "Products", "Customers (RFM)", "Data provenance"]
COMMAND = "retailpulse analytics export-reference"
CURRENCY_SYMBOLS = "$£€¥₹"


@pytest.fixture(autouse=True)
def fresh_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """tmp/data with synthetic, valid reference exports in tmp/data/reference."""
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
    base = tmp_path / "data"
    export_reference(tmp_path / "processed" / "online_retail_clean.csv", base / "reference")
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(base))
    return base


def run_app() -> AppTest:
    return AppTest.from_file(str(APP), default_timeout=60).run()


def texts(at: AppTest) -> list[str]:
    elements = [*at.markdown, *at.caption, *at.info, *at.warning, *at.error, *at.success,
                *at.subheader, *at.title, *at.code]
    return [e.value for e in elements]


def metrics(at: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in at.metric}


def frame_with(at: AppTest, column: str):
    return next(d.value for d in at.dataframe if column in d.value.columns)


# ----------------------------------------------------------------------- startup & sections


def test_starts_cleanly_with_synthetic_exports(data_dir):
    at = run_app()
    assert not at.exception
    assert not at.error
    assert at.title[0].value == "RetailPulse"
    assert [t.label for t in at.tabs] == TABS


def test_overview_kpis_use_exact_values(data_dir):
    m = metrics(run_app())
    assert m == {
        "Valid-sale revenue": "30.80",
        "Valid-sale rows": "4",
        "Valid units": "7",
        "Known customers": "2",
        "Customer-attributed revenue": "15.80",
        "Unattributed revenue (derived)": "15.00",
    }


def test_no_currency_symbol_anywhere(data_dir):
    at = run_app()
    shown = [*texts(at), *metrics(at).values()]
    assert not any(sym in s for s in shown for sym in CURRENCY_SYMBOLS)
    assert any("does not state the currency" in s for s in texts(at))


def all_text(at: AppTest) -> list[str]:
    """Every user-visible text element, including the sidebar, code blocks and expander labels."""
    elements = [*at.markdown, *at.caption, *at.info, *at.warning, *at.error, *at.success,
                *at.subheader, *at.title, *at.code, *at.sidebar.markdown, *at.sidebar.caption]
    return [e.value for e in elements] + [x.label for x in at.expander]


def test_one_provenance_notice_says_python_reference_not_hive(data_dir):
    at = run_app()
    notices = [e.value for e in at.info if "Python reference baseline" in e.value]
    assert len(notices) == 1
    assert "not Hive query results" in notices[0] and "Data source" in notices[0]
    # the notice is the only place that names the baseline: no badge, no sidebar repeat
    mentions = [t for t in all_text(at) if "reference baseline" in t.lower()]
    assert mentions == notices
    assert not any("rp-pill" in t for t in all_text(at))
    for text in all_text(at):
        lowered = text.lower()
        if "hive" in lowered:
            assert "not hive" in lowered, text


def test_no_local_path_is_shown_anywhere(data_dir):
    at = run_app()
    assert not any("Reference directory" in x.label for x in at.expander)
    for text in all_text(at):
        assert str(data_dir) not in text and str(Path.home()) not in text, text
    sidebar = " ".join(e.value for e in [*at.sidebar.markdown, *at.sidebar.caption])
    assert "Reference exports verified" in sidebar and "Generated (UTC)" in sidebar


def test_package_versions_are_collapsed_diagnostics(data_dir):
    at = run_app()
    labels = [x.label for x in at.expander]
    assert "Package versions at export" not in labels
    diagnostics = next(x for x in at.expander if x.label.startswith("Diagnostics"))
    assert not diagnostics.proto.expanded


def test_unattributed_revenue_is_explained_as_derived(data_dir):
    joined = " ".join(texts(run_app()))
    assert "derived, not exported" in joined
    assert "never assigned to a customer" in joined


def test_partial_month_warning_shown(data_dir):
    at = run_app()
    warnings = [w.value for w in at.warning]
    assert any("Partial month: 2011-03" in w and "not comparable" in w for w in warnings)
    assert any("latest valid sale is dated" in w for w in warnings)
    assert len(warnings) == 1 and len(warnings[0]) < 260  # compact


def test_monthly_table_and_net_revenue_caveat(data_dir):
    at = run_app()
    monthly = frame_with(at, "Gross + cancellations (arithmetic, not net revenue)")
    assert monthly["Month"].tolist() == ["2010-12", "2011-01", "2011-02", "2011-03"]
    assert monthly["Partial month"].tolist() == [False, False, False, True]
    assert any("**not** net revenue" in c.value for c in at.caption)


def number_formats(at: AppTest, column: str) -> dict[str, str]:
    """Display format the grid uses for each column of the table that has `column`."""
    element = next(d for d in at.dataframe if column in d.value.columns)
    config = json.loads(element.proto.columns)
    return {name: c["type_config"]["format"] for name, c in config.items()
            if "type_config" in c and c["type_config"].get("type") == "number"}


def test_money_and_share_columns_keep_their_exact_decimals(data_dir):
    """The grid prints a bare Decimal without trailing zeros (549.10 -> 549.1); every money column
    is given a fixed number of decimals, shares four, and counts/text no number format at all."""
    at = run_app()
    assert not at.exception
    assert number_formats(at, "Gross + cancellations (arithmetic, not net revenue)") == {
        "Gross revenue": "%.2f", "Avg order value": "%.2f", "Cancellation revenue": "%.2f",
        "Gross + cancellations (arithmetic, not net revenue)": "%.2f"}
    assert number_formats(at, "Revenue share (%)") == {
        "Gross revenue": "%.2f", "Revenue share (%)": "%.4f"}
    assert number_formats(at, "Alphabetic-only code") == {"Gross revenue": "%.2f"}
    assert number_formats(at, "Monetary") == {"Monetary": "%.2f"}
    # display only: the values handed to the grid are still the exact Decimals
    monthly = frame_with(at, "Gross + cancellations (arithmetic, not net revenue)")
    assert all(isinstance(v, Decimal) for v in monthly["Gross revenue"])


def test_product_chart_legend_says_what_the_colours_mean(data_dir):
    at = run_app()
    specs = [json.loads(e.proto.spec) for e in at.get("vega_lite_chart")]
    coloured = [s for s in specs if (s.get("encoding", {}).get("color") or {}).get("field")
                == "Alphabetic-only"]
    assert len(coloured) == 1
    assert coloured[0]["encoding"]["color"]["legend"]["title"] == "Alphabetic-only"


def test_country_table_keeps_special_values(data_dir):
    at = run_app()
    countries = frame_with(at, "Revenue share (%)")
    assert set(countries["Country"]) == {"Unspecified", "United Kingdom", "NA"}
    assert any("Unspecified" in c.value and "not dropped" in c.value for c in at.caption)


def test_products_filter_keeps_access_to_all_codes(data_dir):
    at = run_app()
    assert len(frame_with(at, "Stock code")) == 4
    at.radio[0].set_value("Only alphabetic-only codes").run()
    assert not at.exception
    assert frame_with(at, "Stock code")["Stock code"].tolist() == ["POST"]  # fee-type code
    at.radio[0].set_value("Hide alphabetic-only codes").run()
    assert "POST" not in frame_with(at, "Stock code")["Stock code"].tolist()
    at.radio[0].set_value("All codes").run()
    assert len(frame_with(at, "Stock code")) == 4


def test_product_search_and_empty_state(data_dir):
    at = run_app()

    def search_box():  # widget handles go stale after a rerun, so look it up each time
        return next(t for t in at.text_input if t.label.startswith("Search stock code"))

    search_box().set_value("regency").run()
    assert frame_with(at, "Stock code")["Stock code"].tolist() == ["22423"]
    search_box().set_value("zzz-nothing").run()
    assert not at.exception
    assert any("No stock codes match" in i.value for i in at.info)


def test_customers_tab_explains_scores_and_claims_no_segments(data_dir):
    at = run_app()
    joined = " ".join(texts(at))
    assert "R score 5 = most recent" in joined and "F score 5 = most frequent" in joined
    assert "M score 5 = highest spend" in joined
    note = next(i.value for i in at.info if "segmentation" in i.value)
    assert note.startswith("Customer segmentation is not implemented in this version")
    assert "recency, frequency and monetary values" in note
    customers = frame_with(at, "Customer ID")
    assert customers["Customer ID"].tolist() == ["00123", "17850"]  # leading zeros kept
    assert {"R score", "F score", "M score"} <= set(customers.columns)


def test_provenance_lists_hashes_row_counts_and_checks(data_dir):
    at = run_app()
    exports = frame_with(at, "Reference function")
    assert sorted(exports["File"]) == ["country_sales.csv", "customer_rfm.csv",
                                       "monthly_revenue.csv", "top_products.csv"]
    assert exports["SHA-256"].str.len().eq(64).all()
    checks = frame_with(at, "Check")
    assert len(checks) >= 14 and set(checks["Result"]) == {"pass"}
    joined = " ".join(texts(at))
    assert "Source SHA-256" in joined and "Generated (UTC)" in joined


# ----------------------------------------------------------------------- errors


def test_missing_exports_show_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(tmp_path / "empty"))
    at = run_app()
    assert not at.exception
    assert any(COMMAND in e.value for e in at.error)
    assert any(c.value == COMMAND for c in at.code)
    assert not at.metric and not at.tabs
    for text in all_text(at):
        assert str(tmp_path) not in text and str(Path.home()) not in text, text
    assert any("<reference dir>" in e.value for e in at.error)


def test_corrupted_export_is_reported_not_crashed(data_dir):
    path = data_dir / "reference" / "monthly_revenue.csv"
    path.write_text(path.read_text().replace("12.50", "12.51", 1))
    at = run_app()
    assert not at.exception
    assert any("checksum mismatch for monthly_revenue.csv" in e.value for e in at.error)
    assert not at.metric


def test_malformed_manifest_is_reported(data_dir):
    (data_dir / "reference" / "manifest.json").write_text("{broken")
    at = run_app()
    assert not at.exception and any("not valid JSON" in e.value for e in at.error)


# ----------------------------------------------------------------------- error disclosure

CONFIG = Path(__file__).resolve().parents[2] / ".streamlit" / "config.toml"


def test_streamlit_config_hides_error_details_and_keeps_other_settings():
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    assert config["client"]["showErrorDetails"] == "none"
    assert config["server"]["address"] == "127.0.0.1"  # localhost binding unchanged
    assert config["browser"]["gatherUsageStats"] is False  # telemetry setting unchanged
    assert config["theme"]["base"] == "light" and config["theme"]["backgroundColor"] == "#F5F6F8"


@pytest.fixture
def repo_error_setting():
    """Apply the repository's own showErrorDetails value for the test, then restore it."""
    from streamlit import config as st_config

    previous = st_config.get_option("client.showErrorDetails")
    wanted = tomllib.loads(CONFIG.read_text(encoding="utf-8"))["client"]["showErrorDetails"]
    st_config.set_option("client.showErrorDetails", wanted)
    yield wanted
    st_config.set_option("client.showErrorDetails", previous)


def test_unexpected_errors_show_no_traceback_or_details_to_visitors(
    data_dir, monkeypatch, repo_error_setting
):
    leaky = "secret detail at /Users/someone/private/file.csv"

    def boom(*_args, **_kwargs):
        raise RuntimeError(leaky)

    monkeypatch.setattr(dd, "load_reference", boom)
    records: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    from streamlit import error_util  # the logger Streamlit uses for uncaught app exceptions

    handler = Collect()
    error_util._LOGGER.addHandler(handler)
    try:
        at = run_app()
    finally:
        error_util._LOGGER.removeHandler(handler)
    assert len(at.exception) == 1
    shown = at.exception[0]
    assert shown.stack_trace == []
    visible = " ".join([shown.message, shown.type or "", *at.markdown.values, *texts(at)])
    assert "secret detail" not in visible and "/Users/" not in visible
    assert "RuntimeError" not in visible and "load_reference" not in visible
    # the developer still gets the full traceback in the server log (console)
    log = "\n".join(records)
    assert leaky in log and "Traceback" in log and "RuntimeError" in log


def test_expected_missing_data_error_is_unchanged_with_details_hidden(
    tmp_path, monkeypatch, repo_error_setting
):
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(tmp_path / "empty"))
    at = run_app()
    assert not at.exception  # a handled st.error, not an uncaught exception
    assert any("Reference data problem" in e.value and "<reference dir>" in e.value
               for e in at.error)
    assert any(c.value == COMMAND for c in at.code)
    for text in all_text(at):
        assert str(tmp_path) not in text and str(Path.home()) not in text, text


# ----------------------------------------------------------------------- caching & freshness


def test_exports_are_verified_once_per_session_not_per_interaction(data_dir, monkeypatch):
    calls = []
    real = dd.load_reference
    monkeypatch.setattr(dd, "load_reference", lambda *a, **k: calls.append(1) or real(*a, **k))
    at = run_app()
    at.radio[0].set_value("Only alphabetic-only codes").run()
    at.radio[0].set_value("All codes").run()
    assert len(calls) == 1


def test_reload_button_clears_the_cache(data_dir, monkeypatch):
    calls = []
    real = dd.load_reference
    monkeypatch.setattr(dd, "load_reference", lambda *a, **k: calls.append(1) or real(*a, **k))
    at = run_app()
    reload_button = next(b for b in at.sidebar.button if b.label == "Reload data")
    reload_button.click().run()
    assert not at.exception and len(calls) == 2


def test_regenerated_exports_are_picked_up(data_dir):
    at = run_app()
    manifest = data_dir / "reference" / "manifest.json"
    manifest.write_text(manifest.read_text() + "\n")  # changes size and mtime, content still valid
    at.run()
    assert not at.exception and metrics(at)["Valid-sale revenue"] == "30.80"


def test_source_hash_not_computed_until_button_clicked(data_dir, monkeypatch):
    calls = []
    monkeypatch.setattr(dd, "source_status", lambda manifest: calls.append(1) or "matches")
    at = run_app()
    assert calls == []
    next(b for b in at.button if b.label == "Check source freshness").click().run()
    assert len(calls) == 1
    assert any("still matches the hash" in s.value for s in at.success)


@pytest.mark.parametrize(("status", "where", "fragment"), [
    ("changed", "warning", "so they are stale"),
    ("unavailable", "info", "freshness cannot be checked"),
])
def test_freshness_messages(data_dir, monkeypatch, status, where, fragment):
    monkeypatch.setattr(dd, "source_status", lambda manifest: status)
    at = run_app()
    next(b for b in at.button if b.label == "Check source freshness").click().run()
    assert any(fragment in e.value for e in getattr(at, where))


# ----------------------------------------------------------------------- real exports


def test_runs_against_the_real_exports_when_present(monkeypatch):
    monkeypatch.delenv("RETAILPULSE_DATA_DIR", raising=False)
    real = dd.default_reference_dir()
    skip_unless_real_reference(real)
    before = {p.name: p.read_bytes() for p in real.iterdir()}
    at = run_app()
    assert not at.exception and not at.error
    expected = Decimal(dd.load_reference(real).manifest["summary"]["valid_sale_revenue"])
    assert metrics(at)["Valid-sale revenue"] == format(expected, ",.2f")
    assert {p.name: p.read_bytes() for p in real.iterdir()} == before
