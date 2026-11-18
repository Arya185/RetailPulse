import csv
import json
from pathlib import Path

import pandas as pd
import pytest

from retailpulse.analytics.export import EXPORTS, MANIFEST_NAME

COLS = ["InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate", "UnitPrice",
        "CustomerID", "Country"]


def make_raw(rows):
    return pd.DataFrame(rows, columns=COLS)


def missing_reference_files(directory: Path) -> list[str]:
    """The files the real-reference tests read that are absent from ``directory``.

    ``manifest.json`` is tracked in Git but the four export CSVs are ignored (regenerate them with
    ``retailpulse analytics export-reference``), so a fresh clone has the manifest and no CSVs.
    A test that reads the real reference must therefore require all five files, not the manifest
    alone.
    """
    names = [MANIFEST_NAME, *(filename for filename, _, _ in EXPORTS.values())]
    return [name for name in names if not (Path(directory) / name).is_file()]


def skip_reason(directory: Path) -> str:
    return ("real reference exports not generated (missing: "
            f"{', '.join(missing_reference_files(directory))})")


def skip_unless_real_reference(directory: Path) -> None:
    """Skip the calling test unless the manifest and all four export CSVs exist."""
    if missing_reference_files(directory):
        pytest.skip(skip_reason(directory))


def synthetic_beeline_stdout(reference_dir: Path) -> str:
    """Beeline-style tsv2 output (marker rows, then each result set) written from a reference
    directory. SYNTHETIC: it is built from the Python reference exports of a test fixture so the
    parsing and rendering code can run offline. It is NOT Hive output and proves nothing about
    Hive; the live integration tests run the real queries."""
    manifest = json.loads((Path(reference_dir) / MANIFEST_NAME).read_text(encoding="utf-8"))
    out: list[str] = []
    for key, (filename, _, _) in EXPORTS.items():
        out += ["rp_marker\tname", f"RP_SECTION\t{key}"]
        with (Path(reference_dir) / filename).open(newline="", encoding="utf-8") as fh:
            out += ["\t".join(row) for row in csv.reader(fh)]
    summary = manifest["summary"]
    out += [
        "rp_marker\tname", "RP_SECTION\tsummary",
        "table_rows\tvalid_sale_rows\tvalid_units\tvalid_sale_revenue\trfm_snapshot_date",
        "\t".join([str(manifest["source"]["rows"]), str(summary["valid_sale_rows"]),
                    str(summary["valid_units"]), str(summary["valid_sale_revenue"]),
                    str(summary["rfm_snapshot_date"])]),
    ]
    return "\n".join(out) + "\n"
