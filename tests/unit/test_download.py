import io
import urllib.error
import zipfile

import pytest

from retailpulse.ingestion import download as dl


def make_zip_bytes(name="Online Retail.xlsx", payload=b"fake-xlsx"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, payload)
    return buf.getvalue()


class FakeResp(io.BytesIO):
    def __init__(self, data, headers=None):
        super().__init__(data)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(data, headers=None):
    def _open(req, timeout):
        return FakeResp(data, headers)

    return _open


def test_download_success_writes_archive_and_manifest(tmp_path):
    data = make_zip_bytes()
    res = dl.download_dataset(
        tmp_path, opener=opener_for(data, {"Content-Length": str(len(data)), "ETag": "e1"})
    )
    assert res.status == "downloaded" and res.zip_path.read_bytes() == data
    import json

    m = json.loads(res.manifest_path.read_text())
    assert m["source_url"] == dl.DATASET_URL and m["size_bytes"] == len(data)
    assert m["checksum_provided_by_source"] is False and len(m["sha256_computed_locally"]) == 64
    assert m["http_etag"] == "e1" and m["retrieved_at_utc"]
    assert not list(tmp_path.glob("*.part"))


def test_existing_valid_file_not_overwritten(tmp_path):
    first = make_zip_bytes(payload=b"one")
    dl.download_dataset(tmp_path, opener=opener_for(first))

    def must_not_call(req, timeout):
        raise AssertionError("network used")

    res = dl.download_dataset(tmp_path, opener=must_not_call)
    assert res.status == "exists" and res.zip_path.read_bytes() == first


def test_force_replaces_only_after_success(tmp_path):
    old = make_zip_bytes(payload=b"old")
    dl.download_dataset(tmp_path, opener=opener_for(old))

    def fail(req, timeout):
        raise urllib.error.URLError("boom")

    with pytest.raises(dl.DownloadError, match="failed"):
        dl.download_dataset(tmp_path, force=True, opener=fail)
    assert (tmp_path / dl.ZIP_NAME).read_bytes() == old  # untouched
    new = make_zip_bytes(payload=b"new")
    dl.download_dataset(tmp_path, force=True, opener=opener_for(new))
    assert (tmp_path / dl.ZIP_NAME).read_bytes() == new


def test_corrupt_existing_file_requires_force(tmp_path):
    (tmp_path / dl.ZIP_NAME).write_bytes(b"garbage")
    with pytest.raises(dl.DownloadError, match="--force"):
        dl.download_dataset(tmp_path, opener=opener_for(make_zip_bytes()))
    assert (tmp_path / dl.ZIP_NAME).read_bytes() == b"garbage"


def test_network_error_leaves_no_files(tmp_path):
    def fail(req, timeout):
        raise TimeoutError("slow")

    with pytest.raises(dl.DownloadError, match="failed"):
        dl.download_dataset(tmp_path, opener=fail)
    assert list(tmp_path.iterdir()) == []


def test_truncated_download_rejected(tmp_path):
    data = make_zip_bytes()
    with pytest.raises(dl.DownloadError, match="Incomplete"):
        dl.download_dataset(
            tmp_path, opener=opener_for(data, {"Content-Length": str(len(data) + 10)})
        )
    assert list(tmp_path.iterdir()) == []


def test_non_zip_payload_rejected(tmp_path):
    with pytest.raises(dl.DownloadError, match="not a valid zip"):
        dl.download_dataset(tmp_path, opener=opener_for(b"<html>captive portal</html>"))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "url", ["http://archive.ics.uci.edu/x.zip", "https://evil.example.com/x.zip"]
)
def test_non_official_url_refused(tmp_path, url):
    with pytest.raises(dl.DownloadError, match="non-official"):
        dl.download_dataset(tmp_path, url=url, opener=opener_for(b""))


def test_extract_workbook_uses_basename_only(tmp_path):
    z = tmp_path / "a.zip"
    z.write_bytes(make_zip_bytes(name="../../evil/Online Retail.xlsx", payload=b"X"))
    out = dl.extract_workbook(z, tmp_path)
    assert out == tmp_path / "Online Retail.xlsx" and out.read_bytes() == b"X"
