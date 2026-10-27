"""`retailpulse analytics ...` subcommands."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from retailpulse.analytics.export import CLEAN_NAME, ExportError, export_reference
from retailpulse.config import Settings


def add_analytics_parser(sub: argparse._SubParsersAction) -> None:
    analytics = sub.add_parser("analytics", help="Python reference analytics (local only)")
    a = analytics.add_subparsers(dest="analytics_command", required=True)
    ex = a.add_parser(
        "export-reference",
        help="Export reference baselines (CSV + manifest) for the dashboard and Hive checks",
    )
    ex.add_argument(
        "--input", type=Path, help=f"Cleaned CSV (default: data/processed/{CLEAN_NAME})"
    )
    ex.add_argument("--output-dir", type=Path, help="Destination (default: data/reference)")


def run_analytics(args: argparse.Namespace) -> int:
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"config: ERROR {exc}", file=sys.stderr)
        return 1
    if args.analytics_command != "export-reference":
        return 2
    source = args.input or settings.data_dir / "processed" / CLEAN_NAME
    out_dir = args.output_dir or settings.data_dir / "reference"
    try:
        manifest = export_reference(source, out_dir)
    except (ExportError, ValueError) as exc:
        print(f"export-reference: ERROR {exc}", file=sys.stderr)
        return 1
    print(f"source:   {source} (sha256 {manifest['source']['sha256'][:16]}..., "
          f"{manifest['source']['rows']:,} rows)")
    for name, info in manifest["exports"].items():
        print(f"export:   {out_dir / name} ({info['rows']:,} rows)")
    print(f"manifest: {out_dir / 'manifest.json'}")
    passed = sum(c["passed"] for c in manifest["checks"])
    print(f"checks:   {passed}/{len(manifest['checks'])} passed")
    return 0
