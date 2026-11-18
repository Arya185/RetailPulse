"""Shared fixtures: the offline chain raw workbook -> clean -> export-reference -> Hive-format
fixture. Everything lives under tmp_path; the real data/ directory is never touched.

The "Hive" files built here are an OFFLINE FIXTURE derived from the Python reference exports.
They are NOT Hive output and prove nothing about a live Hive run.
"""

import csv
import hashlib
from pathlib import Path

import pandas as pd
import pytest

from retailpulse.pipeline import main
from tests.unit.helpers import make_raw

REPO = Path(__file__).resolve().parents[2]
TABLES = ["monthly_revenue", "country_sales", "top_products", "customer_rfm"]

# Two customers, three months, three countries, a cancellation, an unattributed sale.
UK = "United Kingdom"
ROWS = [
    ["536365", "85123A", "WHITE HANGING HEART", 6, "2010-12-01 08:26:00", 2.55, "17850", UK],
    ["536365", "71053", "LANTERN, METAL", 6, "2010-12-01 08:26:00", 3.39, "17850", UK],
    ["536366", "22752", "NESTING BOXES", 2, "2010-12-02 09:00:00", 7.65, "00123", "France"],
    ["536400", "85123A", "WHITE HANGING HEART", 3, "2011-01-10 10:00:00", 2.55, "00123", "France"],
    ["536401", "22423", "CAKE STAND", 1, "2011-02-14 11:30:00", 12.75, None, "Germany"],
    ["C536402", "85123A", "WHITE HANGING HEART", -1, "2011-02-15 12:00:00", 2.55, "17850", UK],
]


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    return rows[0], rows[1:]


def write_tsv(path, header, body):
    Path(path).write_text("".join("\t".join(r) + "\n" for r in [header, *body]), encoding="utf-8")


def sha256_tree(root: Path) -> dict[str, str]:
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture(autouse=True)
def real_data_untouched():
    """Fail if a test changes the real data/reference or data/hive directories."""
    before = {d: sha256_tree(REPO / "data" / d) for d in ("reference", "hive")}
    yield
    after = {d: sha256_tree(REPO / "data" / d) for d in ("reference", "hive")}
    assert before == after, "an integration test modified the real data/ directory"


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(d))
    return d


@pytest.fixture
def write_workbook(data_dir):
    def _write(rows=ROWS):
        raw = data_dir / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        df = make_raw(rows)
        df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"])
        df.to_excel(raw / "Online Retail.xlsx", index=False)
    return _write


@pytest.fixture
def chain(data_dir, write_workbook, capsys):
    """Run clean, validate and export-reference through the CLI entry point."""
    write_workbook()
    assert main(["data", "clean"]) == 0
    assert main(["data", "validate"]) == 0
    assert main(["analytics", "export-reference"]) == 0
    capsys.readouterr()
    return data_dir


@pytest.fixture
def offline_hive_dir(chain):
    """OFFLINE FIXTURE, NOT HIVE OUTPUT: reference exports rewritten as Beeline-style tsv2."""
    out = chain / "offline_fixture_not_hive_output"
    out.mkdir()
    for table in TABLES:
        header, body = read_csv(chain / "reference" / f"{table}.csv")
        write_tsv(out / f"{table}.tsv", header, body)
    return out
