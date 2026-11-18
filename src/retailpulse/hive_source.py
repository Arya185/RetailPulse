"""Live Hive data for the dashboard. No Streamlit imports.

The dashboard's six sections read the same four tables as the Python reference (monthly revenue,
country sales, top products, customer RFM). This module produces them from **live HiveServer2
query results** instead of the reference CSVs:

* Connection: the project's established Hive integration is Beeline (docs/hive.md). The host has
  no Beeline binary and there is no Python Hive client in the project, so the queries run through
  the Beeline that ships in the existing ``retailpulse-hive-1`` container (``docker exec -i``), or
  through a host ``beeline`` if one is on the PATH. Nothing is created, started or removed.
  HiveServer2 uses simple authentication (no password); the only identity is the user name
  ``hadoop``.
* Queries: the four ``hql/export/*.hql`` files that produced the verified exports, unchanged (they
  select from the views ``v_monthly_revenue``, ``v_country_sales``, ``v_top_products`` and
  ``v_customer_rfm``, which hold the revenue, date, product and RFM rules), plus one read-only
  summary query over ``retail_transactions``. All five run in ONE Beeline session, so a load opens
  a single connection however many charts the dashboard draws.
* Parsing: the same strict parsers as the reference loader (``dashboard_data.parse_table``) and the
  same cross-table checks, so a malformed or inconsistent Hive result is an error, not a chart.

Everything is read-only (``SELECT`` only). Failures raise ``HiveUnavailable`` (cannot connect) or
``HiveQueryError`` (connected but the queries failed or returned something unusable); the
dashboard shows them and never presents Python reference data as Hive data.
"""

from __future__ import annotations

import re
import shutil
import socket
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

from retailpulse.analytics.export import EXPORTS
from retailpulse.config import Settings
from retailpulse.dashboard_data import (
    KIND_BY_TABLE,
    DerivedFigures,
    ReferenceData,
    ReferenceDataError,
    check_consistency,
    parse_decimal,
    parse_int,
    parse_table,
    project_root,
)

MARKER_COLUMNS = ["rp_marker", "name"]
MARKER = "RP_SECTION"
SUMMARY = "summary"
IN_CONTAINER_URL = "jdbc:hive2://127.0.0.1:10000/default"
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SUMMARY_COLUMNS = ["table_rows", "valid_sale_rows", "valid_units", "valid_sale_revenue",
                   "rfm_snapshot_date"]

# One scan of the typed table. Same definitions as the reference summary: a valid sale is
# ``is_valid_sale``; revenue is the stored ``line_revenue`` summed exactly (DECIMAL, never float);
# the RFM snapshot day is the day after the latest valid sale (as in
# hql/analytics/customer_rfm.hql).
SUMMARY_SQL = """\
SELECT
  CAST(COUNT(*) AS STRING) AS table_rows,
  CAST(SUM(IF(is_valid_sale, 1, 0)) AS STRING) AS valid_sale_rows,
  CAST(SUM(IF(is_valid_sale, quantity, 0)) AS STRING) AS valid_units,
  CAST(SUM(IF(is_valid_sale, line_revenue, 0)) AS STRING) AS valid_sale_revenue,
  date_format(date_add(date_format(MAX(IF(is_valid_sale, invoice_ts, NULL)), 'yyyy-MM-dd'), 1),
              'yyyy-MM-dd') AS rfm_snapshot_date
FROM ${hivevar:db}.retail_transactions;
"""

VIEWS = {
    "monthly_revenue": "v_monthly_revenue",
    "country_sales": "v_country_sales",
    "top_products": "v_top_products",
    "customer_rfm": "v_customer_rfm",
}


class HiveUnavailable(RuntimeError):
    """HiveServer2 can not be reached (port closed, no client available, connection refused)."""


class HiveQueryError(RuntimeError):
    """Hive was reached but the queries failed, timed out or returned unusable output."""


@dataclass(frozen=True)
class HiveConnection:
    host: str
    port: int
    database: str
    container: str
    user: str
    timeout: int

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> HiveConnection:
        s = settings or Settings.from_env()
        return cls(s.hive_host, s.hive_port, s.hive_database, s.hive_container, s.hdfs_user,
                   s.hive_timeout)

    def validate(self) -> None:
        if not _IDENTIFIER.fullmatch(self.database):
            raise HiveQueryError(f"not a valid Hive database name: {self.database!r}")
        if not _IDENTIFIER.fullmatch(self.user):
            raise HiveQueryError("not a valid user name for Hive")

    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"


Runner = Callable[..., subprocess.CompletedProcess]


# --------------------------------------------------------------------------- connection


def probe(conn: HiveConnection, timeout: float = 3.0) -> None:
    """Fail fast, before any query, when nothing is listening on the HiveServer2 port."""
    try:
        with socket.create_connection((conn.host, conn.port), timeout=timeout):
            return
    except OSError as exc:
        raise HiveUnavailable(
            f"HiveServer2 does not answer at {conn.endpoint} ({exc.__class__.__name__})."
        ) from exc


def beeline_command(conn: HiveConnection, which: Callable[[str], str | None] = shutil.which
                    ) -> list[str]:
    """The Beeline command reading its script on stdin: host client if present, else the one in
    the existing Hive container. Output is tab-separated (tsv2) with no decoration."""
    common = ["--silent=true", "--outputformat=tsv2", "--hivevar", f"db={conn.database}",
              "-f", "/dev/stdin"]
    host_client = which("beeline")
    if host_client:
        return [host_client, "-u", f"jdbc:hive2://{conn.host}:{conn.port}/default",
                "-n", conn.user, *common]
    docker = which("docker")
    if not docker:
        raise HiveUnavailable("neither beeline nor docker is available to reach Hive")
    return [docker, "exec", "-i", "-e", "HADOOP_CLASSPATH=/opt/beeline-client",
            "-e", "HADOOP_CONF_DIR=/opt/hive/conf", "-e", f"HADOOP_USER_NAME={conn.user}",
            conn.container, "beeline", "-u", IN_CONTAINER_URL, *common]


# --------------------------------------------------------------------------- script and output


def export_sql_path(table: str, root: Path | None = None) -> Path:
    return (root or project_root()) / "hql" / "export" / f"{table}.hql"


def build_script(root: Path | None = None) -> str:
    """One Beeline script: for every section a marker query, then that section's query."""
    parts = []
    for table in EXPORTS:
        text = export_sql_path(table, root).read_text(encoding="utf-8")
        parts.append(f"SELECT '{MARKER}' AS rp_marker, '{table}' AS name;\n{text.rstrip()}\n")
    parts.append(f"SELECT '{MARKER}' AS rp_marker, '{SUMMARY}' AS name;\n{SUMMARY_SQL}")
    return "\n".join(parts)


def split_sections(stdout: str) -> dict[str, list[list[str]]]:
    """Split Beeline's tsv2 output at the marker rows into ``{section: [header, *rows]}``."""
    sections: dict[str, list[list[str]]] = {}
    current: list[list[str]] | None = None
    lines = stdout.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].split("\t") == MARKER_COLUMNS and i + 1 < len(lines):
            cells = lines[i + 1].split("\t")
            if len(cells) == 2 and cells[0] == MARKER:
                current = sections.setdefault(cells[1], [])
                i += 2
                continue
        if current is not None and lines[i] != "":
            current.append(lines[i].split("\t"))
        i += 1
    return sections


def run_script(conn: HiveConnection, script: str, runner: Runner = subprocess.run
               ) -> subprocess.CompletedProcess:
    cmd = beeline_command(conn)
    try:
        proc = runner(cmd, input=script, capture_output=True, text=True, timeout=conn.timeout,
                      check=False)
    except subprocess.TimeoutExpired as exc:
        raise HiveQueryError(f"the Hive queries did not finish within {conn.timeout} s") from exc
    except OSError as exc:
        raise HiveUnavailable(f"could not start the Beeline client ({exc.__class__.__name__})"
                              ) from exc
    if proc.returncode != 0:
        tail = " ".join((proc.stderr or "").strip().splitlines()[-3:])[-400:]
        if re.search(r"No such container|is not running|Cannot connect to the Docker", tail):
            raise HiveUnavailable(f"the Hive container is not available: {tail}")
        if re.search(r"Could not open connection|Connection refused|Unable to connect", tail):
            raise HiveUnavailable(f"Beeline could not connect to HiveServer2: {tail}")
        raise HiveQueryError(f"Beeline exited with status {proc.returncode}: {tail}")
    return proc


# --------------------------------------------------------------------------- loading


def _summary_values(rows: list[list[str]]) -> dict[str, str]:
    if len(rows) != 2 or rows[0] != SUMMARY_COLUMNS or len(rows[1]) != len(SUMMARY_COLUMNS):
        raise HiveQueryError(f"the summary query returned an unexpected result: {rows[:2]}")
    return dict(zip(SUMMARY_COLUMNS, rows[1], strict=True))


def parse_results(stdout: str, conn: HiveConnection, queried_at: datetime) -> ReferenceData:
    """Turn Beeline output into the dashboard's data, with the reference loader's checks."""
    sections = split_sections(stdout)
    missing = [name for name in (*EXPORTS, SUMMARY) if not sections.get(name)]
    if missing:
        raise HiveQueryError(f"Hive returned no result for: {', '.join(missing)}")
    frames: dict[str, pd.DataFrame] = {}
    try:
        for key, (_, _, columns) in EXPORTS.items():
            header, *records = sections[key]
            frames[key] = parse_table(f"{key} (Hive)", header, records, columns,
                                      KIND_BY_TABLE[key])
        raw = _summary_values(sections[SUMMARY])
        total = parse_decimal(raw["valid_sale_revenue"])
        valid_rows, valid_units = parse_int(raw["valid_sale_rows"]), parse_int(raw["valid_units"])
        table_rows = parse_int(raw["table_rows"])
        known = check_consistency(frames, total)
    except (ValueError, ReferenceDataError) as exc:
        raise HiveQueryError(f"Hive returned an unusable result: {exc}") from exc

    products = frames["top_products"].sort_values("revenue_rank")
    alpha = products.loc[products["is_alpha_only_code"], "stock_code"].astype(str).tolist()
    summary = {
        "valid_sale_revenue": str(total),
        "valid_sale_rows": valid_rows,
        "valid_units": valid_units,
        "rfm_snapshot_date": raw["rfm_snapshot_date"] or None,
        "alpha_only_codes": alpha,
    }
    stamp = queried_at.astimezone(UTC).replace(microsecond=0).isoformat()
    provenance = {
        "endpoint": conn.endpoint,
        "database": conn.database,
        "user": conn.user,
        "queried_at_utc": stamp,
        "table": f"{conn.database}.retail_transactions",
        "table_rows": table_rows,
        "views": {f"{conn.database}.{view}": key for key, view in VIEWS.items()},
        "rows": {key: len(frames[key]) for key in EXPORTS},
        "queries": [f"hql/export/{key}.hql" for key in EXPORTS] + ["summary query (below)"],
        "summary_sql": SUMMARY_SQL,
        "load_checks": [
            ("Monthly, country and product revenue each equal the valid-sale revenue", True),
            ("Customer monetary total does not exceed the valid-sale revenue", True),
            ("Every column header and cell parsed strictly (exact decimals, true/false)", True),
        ],
    }
    return ReferenceData(
        directory=None,
        manifest={"summary": summary, "generated_at_utc": stamp},
        monthly=frames["monthly_revenue"],
        countries=frames["country_sales"],
        products=frames["top_products"],
        customers=frames["customer_rfm"],
        derived=DerivedFigures(total, known, total - known),
        source="hive",
        hive=provenance,
    )


def load_hive_data(conn: HiveConnection | None = None, runner: Runner = subprocess.run,
                   now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> ReferenceData:
    """Query live Hive once (one connection) and return the dashboard data.

    Raises ``HiveUnavailable`` or ``HiveQueryError``; never returns reference data.
    """
    conn = conn or HiveConnection.from_settings()
    conn.validate()
    probe(conn)
    script = build_script()
    proc = run_script(conn, script, runner)
    return parse_results(proc.stdout, conn, now())


def _missing(value) -> bool:
    return value is None or value is pd.NA


def hive_frames_equal(left: pd.DataFrame, right: pd.DataFrame) -> bool:
    """Exact equality of two result frames (Decimal compared as numbers, so 12.5 == 12.50;
    a missing value only equals a missing value)."""
    if list(left.columns) != list(right.columns) or len(left) != len(right):
        return False
    for column in left.columns:
        for a, b in zip(left[column].tolist(), right[column].tolist(), strict=True):
            if _missing(a) or _missing(b):
                if not (_missing(a) and _missing(b)):
                    return False
            elif isinstance(a, Decimal) or isinstance(b, Decimal):
                if Decimal(a) != Decimal(b):
                    return False
            elif a != b:
                return False
    return True
