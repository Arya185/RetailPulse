"""`retailpulse data ...` subcommands: inspect, download, clean, validate."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from retailpulse.config import Settings
from retailpulse.ingestion.download import (
    MANIFEST_NAME,
    ZIP_NAME,
    DownloadError,
    download_dataset,
    extract_workbook,
)
from retailpulse.preprocessing.clean import (
    CleaningConfig,
    SchemaError,
    clean_dataframe,
    file_sha256,
    read_workbook,
)
from retailpulse.preprocessing.outputs import (
    parquet_available,
    validate_processed,
    write_outputs,
)

WORKBOOK_NAME = "Online Retail.xlsx"


def add_data_parser(sub: argparse._SubParsersAction) -> None:
    data = sub.add_parser("data", help="Dataset ingestion, cleaning and validation (local only)")
    ds = data.add_subparsers(dest="data_command", required=True)

    ds.add_parser("inspect", help="Show raw files, manifest and workbook structure")

    dl = ds.add_parser("download", help="Download the official UCI Online Retail dataset")
    dl.add_argument("--force", action="store_true", help="Replace an existing archive")
    dl.add_argument("--timeout", type=float, default=60.0, help="Network timeout in seconds")

    cl = ds.add_parser("clean", help="Clean the raw workbook into interim/processed outputs")
    cl.add_argument("--input", type=Path, help=f"Workbook path (default: data/raw/{WORKBOOK_NAME})")
    cl.add_argument("--keep-duplicates", action="store_true", help="Do not reject exact duplicates")
    cl.add_argument("--parquet", action="store_true", help="Also write Parquet (needs pyarrow)")

    ds.add_parser("validate", help="Validate processed outputs against the documented schema")


def _dirs(settings: Settings) -> tuple[Path, Path, Path]:
    d = settings.data_dir
    return d / "raw", d / "interim", d / "processed"


def cmd_inspect(settings: Settings) -> int:
    raw, interim, processed = _dirs(settings)
    print(f"raw dir:       {raw}")
    for p in sorted(raw.glob("*")) if raw.is_dir() else []:
        if p.name != ".gitkeep":
            print(f"  {p.name}  ({p.stat().st_size:,} bytes)")
    manifest = raw / MANIFEST_NAME
    if manifest.exists():
        m = json.loads(manifest.read_text())
        print(f"manifest:      source={m.get('source_url')} retrieved={m.get('retrieved_at_utc')}")
    else:
        print("manifest:      (none; dataset not downloaded)")
    wb = raw / WORKBOOK_NAME
    if wb.exists():
        import openpyxl

        book = openpyxl.load_workbook(wb, read_only=True)
        ws = book.worksheets[0]
        header = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
        rows = (ws.max_row or 1) - 1
        print(f"workbook:      sheet={ws.title!r} columns={header} data_rows~{rows}")
        book.close()
    for name, d in (("interim", interim), ("processed", processed)):
        files = [p.name for p in d.glob("*") if p.name != ".gitkeep"] if d.is_dir() else []
        print(f"{name} files:".ljust(15) + (", ".join(sorted(files)) or "(none)"))
    return 0


def cmd_download(settings: Settings, args: argparse.Namespace) -> int:
    raw, _, _ = _dirs(settings)
    try:
        result = download_dataset(raw, force=args.force, timeout=args.timeout)
        workbook = extract_workbook(result.zip_path, raw, force=args.force)
    except DownloadError as exc:
        print(f"download: ERROR {exc}", file=sys.stderr)
        return 1
    print(f"download: {result.status}")
    print(f"archive:  {result.zip_path} ({result.size_bytes:,} bytes)")
    print(f"workbook: {workbook}")
    print(f"manifest: {result.manifest_path}")
    return 0


def cmd_clean(settings: Settings, args: argparse.Namespace) -> int:
    raw, interim, processed = _dirs(settings)
    source = args.input or raw / WORKBOOK_NAME
    config = CleaningConfig(drop_exact_duplicates=not args.keep_duplicates)
    if args.parquet and not parquet_available():
        print("clean: ERROR pyarrow not installed; run: uv pip install -e '.[parquet]'",
              file=sys.stderr)
        return 1
    try:
        df = read_workbook(source)
        result = clean_dataframe(df, config)
        paths = write_outputs(
            result,
            processed,
            interim,
            config=config,
            source_file=source.name,
            source_sha256=file_sha256(source),
            parquet=args.parquet,
        )
    except (FileNotFoundError, SchemaError) as exc:
        print(f"clean: ERROR {exc}", file=sys.stderr)
        return 1
    r = result.report
    print(f"input rows:    {r['input_rows']:,}")
    print(f"output rows:   {r['output_rows']:,}")
    print(f"rejected rows: {r['rejected_rows']:,}  {r['rejected_by_reason']}")
    print(f"cancellations: {r['cancellation_rows']:,}")
    print(f"missing cust.: {r['missing_customer_rows']:,}")
    for label, p in paths.items():
        print(f"{label}: {p}")
    return 1 if r["validation_failures"] else 0


def cmd_validate(settings: Settings) -> int:
    _, _, processed = _dirs(settings)
    failures = validate_processed(processed)
    if failures:
        for f in failures:
            print(f"validate: FAIL {f}", file=sys.stderr)
        return 1
    print(f"validate: OK ({processed})")
    return 0


def run_data(args: argparse.Namespace) -> int:
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"config: ERROR {exc}", file=sys.stderr)
        return 1
    match args.data_command:
        case "inspect":
            return cmd_inspect(settings)
        case "download":
            return cmd_download(settings, args)
        case "clean":
            return cmd_clean(settings, args)
        case "validate":
            return cmd_validate(settings)
    return 2


__all__ = ["ZIP_NAME", "add_data_parser", "run_data"]
