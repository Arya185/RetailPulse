"""RetailPulse command-line entry point."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from retailpulse import __version__
from retailpulse.analytics_cli import add_analytics_parser, run_analytics
from retailpulse.config import Settings
from retailpulse.data_cli import add_data_parser, run_data
from retailpulse.hdfs_health import check_hdfs
from retailpulse.hive_cli import add_hive_parser, run_hive


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="retailpulse", description="RetailPulse pipeline CLI")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    health_p = sub.add_parser("health", help="Check local configuration")
    health_p.add_argument(
        "--hdfs", action="store_true", help="Also check HDFS connectivity (needs the Docker stack)"
    )
    add_data_parser(sub)
    add_analytics_parser(sub)
    add_hive_parser(sub)
    return parser


def health(check_hdfs_flag: bool = False) -> int:
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"config: ERROR {exc}", file=sys.stderr)
        return 1
    print("config: OK")
    print(f"data_dir: {settings.data_dir} (exists={settings.data_dir.is_dir()})")
    print(f"hdfs_url: {settings.hdfs_url}")
    print(f"hive: {settings.hive_host}:{settings.hive_port}/{settings.hive_database}")
    if check_hdfs_flag:
        status = check_hdfs(settings.hdfs_url)
        print(f"hdfs: {'OK' if status.ok else 'ERROR'} {status.message}")
        return 0 if status.ok else 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "health":
        return health(args.hdfs)
    if args.command == "data":
        return run_data(args)
    if args.command == "analytics":
        return run_analytics(args)
    if args.command == "hive":
        return run_hive(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
