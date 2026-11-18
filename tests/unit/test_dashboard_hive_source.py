"""The dashboard's data-source behaviour: live Hive, the labelled Python fallback, retry/refresh.

Offline: ``hive_source.load_hive_data`` is replaced by a fake that returns data parsed from
SYNTHETIC Beeline output (written from a temporary Python reference fixture) or raises the errors a
real failure would. A pass here proves the dashboard's behaviour, not that real Hive works; the
live-Hive integration tests run the real queries.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

import retailpulse.hive_source as hs  # noqa: E402
from retailpulse.analytics.export import export_reference  # noqa: E402
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe  # noqa: E402
from retailpulse.preprocessing.outputs import write_outputs  # noqa: E402
from tests.unit.helpers import make_raw, synthetic_beeline_stdout  # noqa: E402

APP = Path(__file__).resolve().parents[2] / "dashboard" / "app.py"
TABS = ["Overview", "Monthly", "Countries", "Products", "Customers (RFM)", "Data provenance"]
CONN = hs.HiveConnection("localhost", 10000, "retailpulse", "retailpulse-hive-1", "hadoop", 30)
WHEN = datetime(2026, 11, 17, 4, 14, 5, tzinfo=UTC)
LIVE = "Live Hive"
PYTHON = "Python reference baseline"


@pytest.fixture(autouse=True)
def fresh_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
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


@pytest.fixture
def hive_ok(data_dir, monkeypatch):
    """A Hive that answers; ``calls`` counts the loads."""
    monkeypatch.setenv("RETAILPULSE_DASHBOARD_SOURCE", "hive")
    data = hs.parse_results(synthetic_beeline_stdout(data_dir / "reference"), CONN, WHEN)
    calls = []

    def fake(conn=None, **kwargs):
        calls.append(1)
        return data

    monkeypatch.setattr(hs, "load_hive_data", fake)
    return calls


def hive_down(monkeypatch, error):
    monkeypatch.setenv("RETAILPULSE_DASHBOARD_SOURCE", "hive")
    calls = []

    def fake(conn=None, **kwargs):
        calls.append(1)
        raise error

    monkeypatch.setattr(hs, "load_hive_data", fake)
    return calls


def run_app() -> AppTest:
    return AppTest.from_file(str(APP), default_timeout=60).run()


def metrics(at):
    return {m.label: m.value for m in at.metric}


def banners(at):
    return [e.value for e in (*at.info, *at.warning)]


def sidebar_text(at):
    return " ".join(e.value for e in at.sidebar.markdown)


def button(at, label):
    return next(b for b in at.sidebar.button if b.label == label)


# ------------------------------------------------------------------ live Hive


def test_live_hive_shows_the_live_indicator_and_not_the_python_banner(hive_ok):
    at = run_app()
    assert not at.exception and not at.error
    notices = [t for t in banners(at) if "Data source" in t]
    assert len(notices) == 1 and notices[0].startswith("**Data source: Live Hive.**")
    assert "2026-11-17T04:14:05+00:00" in notices[0] and "`retailpulse`" in notices[0]
    assert not any("reference baseline" in t.lower() for t in banners(at))
    assert not any("not Hive query results" in t for t in banners(at))
    assert [t.label for t in at.tabs] == TABS  # the six sections are kept
    assert hive_ok == [1]


def test_live_hive_figures_are_the_hive_results(hive_ok):
    at = run_app()
    assert metrics(at) == {
        "Valid-sale revenue": "30.80", "Valid-sale rows": "4", "Valid units": "7",
        "Known customers": "2", "Customer-attributed revenue": "15.80",
        "Unattributed revenue (derived)": "15.00",
    }
    customers = next(d.value for d in at.dataframe if "Customer ID" in d.value.columns)
    assert customers["Customer ID"].tolist() == ["00123", "17850"]


def test_live_sidebar_has_status_last_refresh_and_a_refresh_control(hive_ok):
    at = run_app()
    text = sidebar_text(at)
    assert "Live Hive connected" in text and "Last refresh (UTC)" in text
    assert "2026-11-17T04:14:05+00:00" in text
    labels = [b.label for b in at.sidebar.button]
    assert "Refresh from Hive" in labels and "Reload data" not in labels


def test_live_provenance_describes_the_queries_not_the_python_files(hive_ok):
    at = run_app()
    text = " ".join(m.value for m in at.markdown)
    assert "Live Hive query results" in text and "retailpulse.retail_transactions" in text
    assert "hql/export/monthly_revenue.hql" in text
    assert "Source SHA-256" not in text and "export files verified" not in text
    assert any("`retailpulse hive compare`" in c.value for c in at.caption)
    assert any("Summary query" in x.label for x in at.expander)
    for t in [*at.markdown, *at.caption, *at.info, *at.warning, *at.error]:
        assert str(Path.home()) not in t.value


def test_live_mode_does_not_need_the_python_reference_files(hive_ok, tmp_path, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(tmp_path / "empty"))
    at = run_app()
    assert not at.exception and not at.error
    assert metrics(at)["Valid-sale revenue"] == "30.80"


def test_refresh_runs_the_hive_queries_again(hive_ok):
    at = run_app()
    assert hive_ok == [1]
    button(at, "Refresh from Hive").click().run()
    assert hive_ok == [1, 1]
    assert any(t.startswith("**Data source: Live Hive.**") for t in banners(at))


def test_widget_interaction_does_not_reconnect_to_hive(hive_ok):
    at = run_app()
    at.sidebar.radio[0].set_value(PYTHON).run()
    at.sidebar.radio[0].set_value(LIVE).run()
    assert hive_ok == [1]  # served from the cache


# ------------------------------------------------------------------ Hive unavailable


@pytest.mark.parametrize("error,fragment", [
    (hs.HiveUnavailable("HiveServer2 does not answer at localhost:10000."), "does not answer"),
    (hs.HiveQueryError("Beeline exited with status 2: Table not found"), "Table not found"),
])
def test_when_hive_fails_the_fallback_is_visibly_labelled(data_dir, monkeypatch, error, fragment):
    hive_down(monkeypatch, error)
    at = run_app()
    assert not at.exception and not at.error
    warning = next(w.value for w in at.warning if "Data source" in w.value)
    assert "Python reference baseline (fallback)" in warning
    assert "Live Hive is unavailable" in warning and fragment in warning
    assert "not Hive query results" in warning and "docker/stack.sh start" in warning
    assert not any("Data source: Live Hive" in t for t in banners(at))  # never claims to be live
    assert metrics(at)["Valid-sale revenue"] == "30.80"  # the Python reference figures
    text = sidebar_text(at)
    assert "Hive unavailable" in text and "Reference exports verified" in text
    labels = [b.label for b in at.sidebar.button]
    assert "Retry Hive connection" in labels and "Reload data" in labels


def test_the_source_indicator_survives_interaction(data_dir, monkeypatch):
    hive_down(monkeypatch, hs.HiveUnavailable("down"))
    at = run_app()
    at.sidebar.radio[0].set_value(PYTHON).run()
    at.sidebar.radio[0].set_value(LIVE).run()
    assert any("(fallback)" in w.value for w in at.warning)


def test_retry_connects_once_hive_is_back(data_dir, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_DASHBOARD_SOURCE", "hive")
    data = hs.parse_results(synthetic_beeline_stdout(data_dir / "reference"), CONN, WHEN)
    calls = []

    def flaky(conn=None, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise hs.HiveUnavailable("down")
        return data

    monkeypatch.setattr(hs, "load_hive_data", flaky)
    at = run_app()
    assert any("(fallback)" in w.value for w in at.warning)
    button(at, "Retry Hive connection").click().run()
    assert calls == [1, 1]
    assert any(t.startswith("**Data source: Live Hive.**") for t in banners(at))
    assert not any("(fallback)" in w.value for w in at.warning)  # (a partial-month note is fine)


def test_a_failed_attempt_is_not_repeated_on_every_rerun(data_dir, monkeypatch):
    calls = hive_down(monkeypatch, hs.HiveUnavailable("down"))
    at = run_app()
    at.sidebar.radio[0].set_value(PYTHON).run()
    at.sidebar.radio[0].set_value(LIVE).run()
    assert calls == [1]


# ------------------------------------------------------------------ explicit Python choice


def test_choosing_the_python_baseline_shows_the_python_notice_and_skips_hive(hive_ok):
    at = run_app()
    at.sidebar.radio[0].set_value(PYTHON).run()
    notices = [e.value for e in at.info if "Python reference baseline" in e.value]
    assert len(notices) == 1 and "not Hive query results" in notices[0]
    assert not any("Live Hive" in t for t in banners(at))
    assert hive_ok == [1]  # no further Hive query
    assert "Reference exports verified" in sidebar_text(at)


def test_python_is_the_default_when_the_environment_says_so(data_dir, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_DASHBOARD_SOURCE", "python")
    at = run_app()  # the autouse guard fails the test if Hive were queried
    assert at.sidebar.radio[0].value == PYTHON
    assert any("Data source: Python reference baseline" in e.value for e in at.info)


def test_when_hive_and_the_python_files_are_both_missing_both_are_reported(
        tmp_path, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(tmp_path / "nothing"))
    hive_down(monkeypatch, hs.HiveUnavailable("HiveServer2 does not answer"))
    at = run_app()
    errors = " ".join(e.value for e in at.error)
    assert "Live Hive is unavailable" in errors and "Reference data problem" in errors
    assert not at.metric and not at.tabs
