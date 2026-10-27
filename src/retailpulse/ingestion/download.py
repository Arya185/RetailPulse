"""Safe download of the UCI Online Retail dataset (dataset ID 352).

Only the official UCI archive host is accepted. Downloads go to a temporary ``.part`` file in
the destination directory and are renamed atomically after the size and zip integrity checks
pass, so an interrupted download can never leave a half-written dataset behind.

UCI does not publish a checksum for this file. The manifest therefore records a SHA-256 that
this code computed locally (useful for change detection), and states that the source provided
none.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO
from urllib.parse import urlparse

DATASET_PAGE = "https://archive.ics.uci.edu/dataset/352/online+retail"
DATASET_URL = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"
OFFICIAL_HOST = "archive.ics.uci.edu"
ZIP_NAME = "online_retail.zip"
MANIFEST_NAME = "manifest.json"
CHUNK = 1024 * 256

Opener = Callable[..., IO[bytes]]


class DownloadError(RuntimeError):
    """Raised for any acquisition failure, with an actionable message."""


@dataclass(frozen=True)
class DownloadResult:
    status: str  # "downloaded" or "exists"
    zip_path: Path
    manifest_path: Path
    size_bytes: int


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _is_valid_zip(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as zf:
            return zf.testzip() is None and any(n.lower().endswith(".xlsx") for n in zf.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def _check_official(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != OFFICIAL_HOST:
        raise DownloadError(f"Refusing non-official source {url!r}; only https://{OFFICIAL_HOST}")


def _write_manifest(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def download_dataset(
    raw_dir: Path,
    *,
    url: str = DATASET_URL,
    force: bool = False,
    timeout: float = 60.0,
    opener: Opener = urllib.request.urlopen,
) -> DownloadResult:
    """Download the dataset zip into ``raw_dir`` unless a valid copy already exists."""
    _check_official(url)
    raw_dir.mkdir(parents=True, exist_ok=True)
    zip_path = raw_dir / ZIP_NAME
    manifest_path = raw_dir / MANIFEST_NAME

    if zip_path.exists() and not force:
        if _is_valid_zip(zip_path):
            return DownloadResult("exists", zip_path, manifest_path, zip_path.stat().st_size)
        raise DownloadError(
            f"{zip_path} exists but is not a valid dataset archive. "
            "Re-run with --force to replace it "
            "(the old file is kept until the new one is verified)."
        )

    tmp = zip_path.with_suffix(".zip.part")
    request = urllib.request.Request(url, headers={"User-Agent": "retailpulse/0.1"})
    try:
        with opener(request, timeout=timeout) as resp:
            headers = getattr(resp, "headers", None)
            expected = headers.get("Content-Length") if headers else None
            etag = headers.get("ETag") if headers else None
            last_modified = headers.get("Last-Modified") if headers else None
            with tmp.open("wb") as out:
                shutil.copyfileobj(resp, out, CHUNK)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        tmp.unlink(missing_ok=True)
        raise DownloadError(
            f"Download from {url} failed: {exc}. Check your network and re-run; "
            "no existing dataset was modified."
        ) from exc

    size = tmp.stat().st_size
    if expected is not None and expected.isdigit() and int(expected) != size:
        tmp.unlink(missing_ok=True)
        raise DownloadError(f"Incomplete download: got {size} bytes, expected {expected}.")
    if not _is_valid_zip(tmp):
        tmp.unlink(missing_ok=True)
        raise DownloadError("Downloaded file is not a valid zip containing an .xlsx workbook.")

    os.replace(tmp, zip_path)
    _write_manifest(
        manifest_path,
        {
            "dataset": "UCI Online Retail (ID 352)",
            "dataset_page": DATASET_PAGE,
            "source_url": url,
            "retrieved_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "file_name": ZIP_NAME,
            "size_bytes": size,
            "sha256_computed_locally": _sha256(zip_path),
            "checksum_provided_by_source": False,
            "http_etag": etag,
            "http_last_modified": last_modified,
        },
    )
    return DownloadResult("downloaded", zip_path, manifest_path, size)


def extract_workbook(zip_path: Path, raw_dir: Path, *, force: bool = False) -> Path:
    """Extract the .xlsx workbook next to the archive (by basename only; no path traversal)."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            members = [n for n in zf.namelist() if n.lower().endswith(".xlsx")]
            if not members:
                raise DownloadError(f"No .xlsx workbook found inside {zip_path}")
            target = raw_dir / Path(members[0]).name
            if target.exists() and not force:
                return target
            tmp = target.with_suffix(".xlsx.part")
            with zf.open(members[0]) as src, tmp.open("wb") as dst:
                shutil.copyfileobj(src, dst, CHUNK)
            os.replace(tmp, target)
            return target
    except zipfile.BadZipFile as exc:
        raise DownloadError(f"{zip_path} is not a valid zip archive: {exc}") from exc
