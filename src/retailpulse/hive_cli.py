"""`retailpulse hive ...` subcommands (offline tools; nothing here talks to Hive)."""

from __future__ import annotations

import argparse
from pathlib import Path

from retailpulse import hive_compare as hcmp
from retailpulse.dashboard_data import ReferenceDataError

REPORT_NAME = "comparison_report.json"


def add_hive_parser(sub: argparse._SubParsersAction) -> None:
    hive = sub.add_parser("hive", help="Offline tools for Hive export checks")
    h = hive.add_subparsers(dest="hive_command", required=True)
    cmp = h.add_parser(
        "compare",
        help="Compare Hive query exports with the verified Python reference exports",
        description="Compares monthly_revenue, country_sales, top_products and customer_rfm "
        "exports (and an optional checks file) with data/reference. Exit status 0 means every "
        "file matched; 1 means a mismatch or an unusable input.",
    )
    cmp.add_argument("--hive-dir", type=Path, help="Directory with the Hive exports "
                     "(default: <data dir>/hive)")
    cmp.add_argument("--reference-dir", type=Path, help="Reference directory "
                     "(default: <data dir>/reference)")
    cmp.add_argument("--format", choices=sorted(hcmp.FORMATS), default="tsv",
                     help="Layout of the Hive files, declared here and not detected from "
                          "them (default: tsv)")
    cmp.add_argument("--report", type=Path, help=f"JSON report path (default: <hive dir>/"
                     f"{REPORT_NAME})")
    cmp.add_argument("--max-details", type=int, default=hcmp.DEFAULT_MAX_DETAILS,
                     help="Problems listed in detail per file; counts are always complete")


def run_hive(args: argparse.Namespace) -> int:
    if args.hive_command != "compare":
        return 2
    hive_dir = args.hive_dir or hcmp.default_hive_dir()
    if args.max_details < 0:
        hcmp.emit("hive compare: ERROR --max-details must be >= 0", error=True)
        return 1
    try:
        report = hcmp.compare_exports(hive_dir, args.reference_dir, fmt=args.format,
                                      max_details=args.max_details)
        report_path = args.report or Path(hive_dir) / REPORT_NAME
        hcmp.write_report(report, report_path, reference_dir=Path(report["reference_dir"]))
    except (ReferenceDataError, ValueError, OSError) as exc:
        hcmp.emit(f"hive compare: ERROR {exc}", error=True)
        return 1
    hcmp.emit(hcmp.render_summary(report))
    hcmp.emit(f"  report:        {report_path}")
    return 0 if report["status"] == "pass" else 1
