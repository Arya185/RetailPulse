import pandas as pd
import pytest

from retailpulse import data_cli
from retailpulse.ingestion.download import DownloadError
from retailpulse.pipeline import main
from tests.unit.helpers import make_raw


@pytest.fixture(autouse=True)
def tmp_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


@pytest.mark.parametrize("cmd", ["inspect", "download", "clean", "validate"])
def test_help_for_each_command(cmd, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["data", cmd, "--help"])
    assert exc.value.code == 0
    assert "usage" in capsys.readouterr().out.lower()


def test_data_requires_subcommand():
    with pytest.raises(SystemExit) as exc:
        main(["data"])
    assert exc.value.code == 2


def test_clean_missing_input_nonzero(capsys):
    assert main(["data", "clean"]) == 1
    assert "data download" in capsys.readouterr().err


def test_clean_corrupt_workbook_is_a_clear_error_not_a_traceback(tmp_data_dir, capsys):
    raw = tmp_data_dir / "raw"
    raw.mkdir(parents=True)
    (raw / "Online Retail.xlsx").write_bytes(b"this is not a workbook")
    assert main(["data", "clean"]) == 1
    err = capsys.readouterr().err
    assert "not a readable Excel workbook" in err and "Traceback" not in err
    assert not (tmp_data_dir / "processed").exists()  # nothing written from a bad input


def test_validate_without_outputs_nonzero(capsys):
    assert main(["data", "validate"]) == 1
    assert "FAIL" in capsys.readouterr().err


def test_download_failure_nonzero(monkeypatch, capsys):
    def boom(*a, **k):
        raise DownloadError("network down")

    monkeypatch.setattr(data_cli, "download_dataset", boom)
    assert main(["data", "download"]) == 1
    assert "network down" in capsys.readouterr().err


def test_clean_then_validate_end_to_end(tmp_data_dir, good_rows, capsys):
    raw = tmp_data_dir / "raw"
    raw.mkdir(parents=True)
    df = make_raw(good_rows)
    df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"])
    df.to_excel(raw / "Online Retail.xlsx", index=False)
    assert main(["data", "clean"]) == 0
    out = capsys.readouterr().out
    assert "input rows:    3" in out and "output rows:   3" in out
    assert main(["data", "validate"]) == 0
    assert main(["data", "inspect"]) == 0


def test_clean_bad_schema_nonzero(tmp_data_dir, good_rows, capsys):
    raw = tmp_data_dir / "raw"
    raw.mkdir(parents=True)
    make_raw(good_rows).drop(columns=["Country"]).to_excel(raw / "Online Retail.xlsx", index=False)
    assert main(["data", "clean"]) == 1
    assert "Missing required column" in capsys.readouterr().err
