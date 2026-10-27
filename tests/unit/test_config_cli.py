from pathlib import Path

import pytest

from retailpulse.config import Settings
from retailpulse.pipeline import main


def test_defaults_when_env_empty():
    s = Settings.from_env({})
    assert s.hive_port == 10000
    assert s.data_dir == Path("data")


def test_env_overrides():
    s = Settings.from_env({"RETAILPULSE_HIVE_PORT": "10010", "RETAILPULSE_HIVE_HOST": "hive"})
    assert (s.hive_host, s.hive_port) == ("hive", 10010)


def test_invalid_port_raises():
    with pytest.raises(ValueError, match="HIVE_PORT"):
        Settings.from_env({"RETAILPULSE_HIVE_PORT": "abc"})


def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    assert "health" in capsys.readouterr().out


def test_health_ok(capsys, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_HIVE_PORT", "10000")
    assert main(["health"]) == 0
    assert "config: OK" in capsys.readouterr().out


def test_health_bad_config(capsys, monkeypatch):
    monkeypatch.setenv("RETAILPULSE_HIVE_PORT", "nope")
    assert main(["health"]) == 1
    assert "ERROR" in capsys.readouterr().err
