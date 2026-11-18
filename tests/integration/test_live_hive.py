"""OPTIONAL live-Hive smoke test. Skipped unless RETAILPULSE_LIVE_HIVE=1 AND HiveServer2 accepts a
TCP connection on localhost:10000. Read-only (SHOW DATABASES through Beeline); it writes nothing
and never reads stored data/hive evidence. Not part of the default run.
"""

import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

HOST, PORT = "localhost", 10000


def _port_open() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=2):
            return True
    except OSError:
        return False


@pytest.fixture
def live_hive():
    if os.environ.get("RETAILPULSE_LIVE_HIVE") != "1":
        pytest.skip("set RETAILPULSE_LIVE_HIVE=1 to run the live Hive test")
    if not _port_open():
        pytest.skip(f"HiveServer2 not reachable at {HOST}:{PORT}")


CONTAINER = "retailpulse-hive-1"


def _beeline(query: str) -> subprocess.CompletedProcess:
    """Run one read-only statement through Beeline: a host client if present, otherwise the
    client inside the existing Hive container (docker exec only; nothing is created)."""
    url = f"jdbc:hive2://{HOST}:{PORT}/default"
    host_client = shutil.which("beeline")
    if host_client:
        cmd = [host_client, "-u", url, "-n", "hadoop", "--silent=true", "--outputformat=tsv2",
               "-e", query]
    elif shutil.which("docker"):
        cmd = ["docker", "exec", "-e", "HADOOP_CLASSPATH=/opt/beeline-client",
               "-e", "HADOOP_CONF_DIR=/opt/hive/conf", "-e", "HADOOP_USER_NAME=hadoop",
               CONTAINER, "beeline", "-u", "jdbc:hive2://127.0.0.1:10000/default",
               "--silent=true", "--outputformat=tsv2", "-e", query]
    else:
        pytest.skip("neither beeline nor docker is available to run a query")
    return subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)


def test_hiveserver2_answers_read_only_query(live_hive):
    proc = _beeline("SHOW DATABASES")
    assert proc.returncode == 0, proc.stderr[-500:]
    assert "default" in proc.stdout.split()


def test_live_row_count_matches_the_cleaned_dataset(live_hive):
    """A real COUNT(*) on the Hive table, compared with the row count the Python reference
    recorded for the cleaned CSV. This is a fresh live query, not stored evidence."""
    import json

    manifest = json.loads(
        (Path(__file__).resolve().parents[2] / "data" / "reference" / "manifest.json")
        .read_text(encoding="utf-8")
    )
    proc = _beeline("SELECT COUNT(*) FROM retailpulse.retail_transactions")
    assert proc.returncode == 0, proc.stderr[-500:]
    counts = [line for line in proc.stdout.split() if line.isdigit()]
    assert counts, proc.stdout[-300:]
    assert int(counts[-1]) == manifest["source"]["rows"]


# --------------------------------------------------------------------------- dashboard data
# The tests below run the REAL queries the dashboard uses (and the 27 reconciliation checks)
# against the running HiveServer2. They are slow (a minute or more) and only run when enabled.

REPO = Path(__file__).resolve().parents[2]


def _need_reference():
    from tests.unit.helpers import missing_reference_files, skip_reason

    real = REPO / "data" / "reference"
    if missing_reference_files(real):
        pytest.skip(skip_reason(real))
    return real


def test_dashboard_loader_returns_what_the_python_reference_says(live_hive):
    """Fresh live queries through the dashboard's own loader, compared exactly with the Python
    reference (a cross-check of two implementations of the same rules, not an outside oracle)."""
    import retailpulse.dashboard_data as dd
    import retailpulse.hive_source as hs

    real = _need_reference()
    data = hs.load_hive_data()
    ref = dd.load_reference(real)
    assert data.source == "hive" and data.directory is None and data.hive["table_rows"] > 0
    for name in ("monthly", "countries", "products", "customers"):
        mine, theirs = getattr(data, name), getattr(ref, name)
        assert len(mine) == len(theirs), name
        assert hs.hive_frames_equal(mine, theirs), name
    assert data.derived == ref.derived
    for key in ("valid_sale_revenue", "valid_sale_rows", "valid_units", "rfm_snapshot_date"):
        assert str(data.manifest["summary"][key]) == str(ref.manifest["summary"][key]), key
    assert data.manifest["summary"]["alpha_only_codes"] == ref.manifest["summary"][
        "alpha_only_codes"]


def test_live_exports_and_all_27_reconciliation_checks_pass_the_comparator(live_hive, tmp_path):
    """The four export queries and the eight reconciliation batches, run now, written in the
    comparator's tsv layout and compared with data/reference (the `hive compare` contract)."""
    import retailpulse.hive_compare as hcmp
    import retailpulse.hive_source as hs
    from retailpulse.analytics.export import EXPORTS

    real = _need_reference()
    conn = hs.HiveConnection.from_settings()
    conn = hs.HiveConnection(conn.host, conn.port, conn.database, conn.container, conn.user, 900)
    parts = [hs.build_script()]
    batches = sorted((REPO / "hql" / "checks").glob("reconciliation_0*.hql"))
    assert len(batches) == 8
    for batch in batches:
        parts.append(f"SELECT '{hs.MARKER}' AS rp_marker, '{batch.stem}' AS name;\n"
                     + batch.read_text(encoding="utf-8").rstrip() + "\n")
    out = hs.split_sections(hs.run_script(conn, "\n".join(parts)).stdout)
    for table in EXPORTS:
        rows = out[table]
        (tmp_path / f"{table}.tsv").write_text(
            "".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")
    checks = [out[b.stem] for b in batches]
    body = [checks[0][0]] + [r for c in checks for r in c[1:]]
    (tmp_path / "checks.tsv").write_text("".join("\t".join(r) + "\n" for r in body),
                                         encoding="utf-8")
    assert len(body) - 1 == 27
    report = hcmp.compare_exports(tmp_path, real)
    assert report["status"] == "pass", report["failed"]
    assert report["reconciliation"]["status"] == "pass" and report["reconciliation"]["rows"] == 27


def test_dashboard_renders_live_hive_results(live_hive, monkeypatch):
    """The Streamlit app, with no mocks, against the running HiveServer2."""
    st = pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    import retailpulse.dashboard_data as dd

    real = _need_reference()
    expected = dd.load_reference(real).derived.valid_sale_revenue
    monkeypatch.setenv("RETAILPULSE_DASHBOARD_SOURCE", "hive")
    st.cache_data.clear()
    at = AppTest.from_file(str(REPO / "dashboard" / "app.py"), default_timeout=300).run()
    st.cache_data.clear()
    assert not at.exception and not at.error
    notices = [e.value for e in (*at.info, *at.warning) if "Data source" in e.value]
    assert len(notices) == 1 and notices[0].startswith("**Data source: Live Hive.**")
    assert {m.label: m.value for m in at.metric}["Valid-sale revenue"] == format(expected, ",.2f")
    sidebar = " ".join(e.value for e in at.sidebar.markdown)
    assert "Live Hive connected" in sidebar and "Last refresh (UTC)" in sidebar
