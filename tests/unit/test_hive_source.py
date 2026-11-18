"""The dashboard's Hive source, tested offline.

Nothing here reaches Hive. The Beeline output is SYNTHETIC: it is written from the Python
reference exports of a temporary fixture (``synthetic_beeline_stdout``) so that parsing, error
handling and rendering can be tested without Docker. These tests do not show that real Hive
returns these values; ``tests/integration/test_live_hive.py`` runs the real queries.
"""

import subprocess
from datetime import UTC, datetime
from decimal import Decimal

import pytest

import retailpulse.dashboard_data as dd
import retailpulse.hive_source as hs
from retailpulse.analytics.export import export_reference
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe
from retailpulse.preprocessing.outputs import write_outputs
from tests.unit.helpers import make_raw, synthetic_beeline_stdout

CONN = hs.HiveConnection("localhost", 10000, "retailpulse", "retailpulse-hive-1", "hadoop", 30)
WHEN = datetime(2026, 11, 17, 4, 14, 5, tzinfo=UTC)


@pytest.fixture
def reference(tmp_path):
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
    export_reference(tmp_path / "processed" / "online_retail_clean.csv", tmp_path / "reference")
    return tmp_path / "reference"


def completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(["beeline"], returncode, stdout, stderr)


# ------------------------------------------------------------------ connection


def test_settings_default_to_the_existing_container_and_a_timeout():
    s = hs.Settings.from_env({})
    assert (s.hive_container, s.hive_timeout) == ("retailpulse-hive-1", 300)
    conn = hs.HiveConnection.from_settings(s)
    assert (conn.endpoint, conn.database, conn.user) == ("localhost:10000", "retailpulse", "hadoop")


@pytest.mark.parametrize("env", [{"RETAILPULSE_HIVE_TIMEOUT": "x"},
                                 {"RETAILPULSE_HIVE_TIMEOUT": "0"}])
def test_bad_timeout_is_rejected(env):
    with pytest.raises(ValueError, match="HIVE_TIMEOUT"):
        hs.Settings.from_env(env)


def test_beeline_runs_in_the_existing_container_when_there_is_no_host_client():
    cmd = hs.beeline_command(
        CONN, which=lambda name: "/usr/bin/docker" if name == "docker" else None)
    assert cmd[:3] == ["/usr/bin/docker", "exec", "-i"] and "retailpulse-hive-1" in cmd
    assert "HADOOP_USER_NAME=hadoop" in cmd and "db=retailpulse" in cmd
    assert "--outputformat=tsv2" in cmd and cmd[-2:] == ["-f", "/dev/stdin"]
    assert not any(word in " ".join(cmd).lower() for word in ("password", "-w"))


def test_a_host_beeline_is_preferred_and_uses_the_configured_endpoint():
    cmd = hs.beeline_command(CONN, which=lambda name: f"/opt/bin/{name}")
    assert cmd[0] == "/opt/bin/beeline" and "jdbc:hive2://localhost:10000/default" in cmd
    assert "docker" not in " ".join(cmd)


def test_no_client_at_all_is_unavailable_not_a_crash():
    with pytest.raises(hs.HiveUnavailable, match="neither beeline nor docker"):
        hs.beeline_command(CONN, which=lambda name: None)


def test_closed_port_is_unavailable_before_any_query(monkeypatch):
    def refuse(*args, **kwargs):
        raise ConnectionRefusedError

    monkeypatch.setattr(hs.socket, "create_connection", refuse)
    called = []
    with pytest.raises(hs.HiveUnavailable, match="does not answer at localhost:10000"):
        hs.load_hive_data(CONN, runner=lambda *a, **k: called.append(1))
    assert not called  # no Beeline was started


@pytest.mark.parametrize("name", ["bad name", "x;DROP TABLE t", "", "1db"])
def test_database_name_is_validated_before_it_reaches_a_query(name):
    conn = hs.HiveConnection("localhost", 10000, name, "c", "hadoop", 30)
    with pytest.raises(hs.HiveQueryError, match="database name"):
        conn.validate()


# ------------------------------------------------------------------ queries


def test_the_script_reuses_the_four_verified_export_queries_and_one_summary():
    script = hs.build_script()
    for table, view in hs.VIEWS.items():
        assert f"RP_SECTION' AS rp_marker, '{table}' AS name" in script
        assert f"${{hivevar:db}}.{view}" in script
    assert "RP_SECTION' AS rp_marker, 'summary' AS name" in script
    assert "${hivevar:db}.retail_transactions" in script
    lowered = script.lower()
    for forbidden in ("insert ", "drop ", "truncate", "alter ", "create ", "delete ", "load data"):
        assert forbidden not in lowered, forbidden  # SELECT only


def test_summary_sql_defines_valid_sales_like_the_reference():
    assert "IF(is_valid_sale, line_revenue, 0)" in hs.SUMMARY_SQL
    assert "date_add(" in hs.SUMMARY_SQL and "'yyyy-MM-dd'" in hs.SUMMARY_SQL


def test_a_successful_load_returns_the_same_frames_as_the_reference(reference):
    proc = completed(synthetic_beeline_stdout(reference))
    seen = {}

    def runner(cmd, **kwargs):
        seen.update(kwargs, cmd=cmd)
        return proc

    hs_probe = hs.probe
    hs.probe = lambda conn, timeout=3.0: None
    try:
        data = hs.load_hive_data(CONN, runner=runner, now=lambda: WHEN)
    finally:
        hs.probe = hs_probe
    ref = dd.load_reference(reference)
    assert data.source == "hive" and data.directory is None
    assert seen["timeout"] == 30 and seen["input"].count("SELECT 'RP_SECTION'") == 5
    for mine, theirs in ((data.monthly, ref.monthly), (data.countries, ref.countries),
                         (data.products, ref.products), (data.customers, ref.customers)):
        assert hs.hive_frames_equal(mine, theirs)
    assert data.derived == ref.derived
    summary = data.manifest["summary"]
    assert Decimal(summary["valid_sale_revenue"]) == ref.derived.valid_sale_revenue
    assert summary["rfm_snapshot_date"] == ref.manifest["summary"]["rfm_snapshot_date"]
    assert summary["alpha_only_codes"] == ref.manifest["summary"]["alpha_only_codes"]
    assert data.hive["queried_at_utc"] == "2026-11-17T04:14:05+00:00"
    assert data.hive["database"] == "retailpulse" and data.hive["endpoint"] == "localhost:10000"
    assert not any(k in str(data.hive).lower() for k in ("password", "secret", "token"))


def test_rfm_scores_are_taken_from_hive_unchanged(reference):
    """The dashboard does not recompute scores: whatever Hive returns for r/f/m is shown."""
    text = synthetic_beeline_stdout(reference)
    head, _, tail = text.partition("RP_SECTION\tcustomer_rfm\n")
    header, first, rest = tail.split("\n", 2)
    cells = first.split("\t")
    cells[4:7] = ["5", "4", "3"]
    forced = head + "RP_SECTION\tcustomer_rfm\n" + "\n".join([header, "\t".join(cells), rest])
    data = hs.parse_results(forced, CONN, WHEN)
    row = data.customers.iloc[0]
    assert (row["r_score"], row["f_score"], row["m_score"]) == (5, 4, 3)


# ------------------------------------------------------------------ failures


def test_nonzero_exit_with_connection_error_is_unavailable(monkeypatch):
    monkeypatch.setattr(hs, "probe", lambda conn, timeout=3.0: None)
    runner = lambda *a, **k: completed(stderr="Error: Could not open connection to jdbc:hive2://x",  # noqa: E731
                                       returncode=1)
    with pytest.raises(hs.HiveUnavailable, match="could not connect"):
        hs.load_hive_data(CONN, runner=runner)


def test_missing_container_is_unavailable(monkeypatch):
    monkeypatch.setattr(hs, "probe", lambda conn, timeout=3.0: None)
    runner = lambda *a, **k: completed(stderr="Error response from daemon: No such container: x",  # noqa: E731
                                       returncode=1)
    with pytest.raises(hs.HiveUnavailable, match="container is not available"):
        hs.load_hive_data(CONN, runner=runner)


def test_query_failure_is_a_query_error_with_the_beeline_message(monkeypatch):
    monkeypatch.setattr(hs, "probe", lambda conn, timeout=3.0: None)
    runner = lambda *a, **k: completed(stderr="Error: Table not found 'retail_transactions'",  # noqa: E731
                                       returncode=2)
    with pytest.raises(hs.HiveQueryError, match="status 2.*Table not found"):
        hs.load_hive_data(CONN, runner=runner)


def test_timeout_is_a_query_error(monkeypatch):
    monkeypatch.setattr(hs, "probe", lambda conn, timeout=3.0: None)

    def runner(*args, **kwargs):
        raise subprocess.TimeoutExpired("beeline", 30)

    with pytest.raises(hs.HiveQueryError, match="did not finish within 30 s"):
        hs.load_hive_data(CONN, runner=runner)


def test_missing_result_set_is_reported(reference):
    text = synthetic_beeline_stdout(reference).replace("RP_SECTION\ttop_products", "RP_SECTION\tx")
    with pytest.raises(hs.HiveQueryError, match="no result for: top_products"):
        hs.parse_results(text, CONN, WHEN)


@pytest.mark.parametrize("old,new,message", [
    ("\tfalse\n", "\tFALSE\n", "true' or 'false"),          # the Beeline boolean pitfall
    ("month\tgross_revenue", "month\trevenue", "does not match expected columns"),
])
def test_malformed_results_are_rejected_not_charted(reference, old, new, message):
    text = synthetic_beeline_stdout(reference).replace(old, new, 1)
    with pytest.raises(hs.HiveQueryError, match=message):
        hs.parse_results(text, CONN, WHEN)


def test_inconsistent_totals_are_rejected(reference):
    text = synthetic_beeline_stdout(reference)
    lines = text.splitlines()
    i = lines.index("RP_SECTION\tsummary") + 2
    cells = lines[i].split("\t")
    cells[3] = "999.99"
    lines[i] = "\t".join(cells)
    with pytest.raises(hs.HiveQueryError, match="does not equal valid-sale revenue"):
        hs.parse_results("\n".join(lines) + "\n", CONN, WHEN)


def test_error_messages_carry_no_credentials(monkeypatch):
    monkeypatch.setenv("HADOOP_USER_NAME", "hadoop")
    monkeypatch.setattr(hs, "probe", lambda conn, timeout=3.0: None)
    runner = lambda *a, **k: completed(stderr="Error: boom", returncode=1)  # noqa: E731
    with pytest.raises(hs.HiveQueryError) as info:
        hs.load_hive_data(CONN, runner=runner)
    assert "password" not in str(info.value).lower()
