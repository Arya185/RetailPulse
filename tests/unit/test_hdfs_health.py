import io
import json
import urllib.error

from retailpulse import hdfs_health
from retailpulse.hdfs_health import HdfsStatus, check_hdfs
from retailpulse.pipeline import main


def _resp(payload):
    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return R(json.dumps(payload).encode())


def test_ok_with_live_datanode(monkeypatch):
    monkeypatch.setattr(
        hdfs_health.urllib.request,
        "urlopen",
        lambda url, timeout: _resp({"beans": [{"NumLiveDataNodes": 1}]}),
    )
    status = check_hdfs("http://nn:9870/")
    assert status.ok and "1 live" in status.message


def test_no_live_datanodes(monkeypatch):
    monkeypatch.setattr(
        hdfs_health.urllib.request,
        "urlopen",
        lambda url, timeout: _resp({"beans": [{"NumLiveDataNodes": 0}]}),
    )
    status = check_hdfs("http://nn:9870")
    assert not status.ok and "0 live" in status.message


def test_unreachable_is_actionable(monkeypatch):
    def boom(url, timeout):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(hdfs_health.urllib.request, "urlopen", boom)
    status = check_hdfs("http://nn:9870")
    assert not status.ok and "docker compose" in status.message


def test_empty_beans(monkeypatch):
    monkeypatch.setattr(
        hdfs_health.urllib.request, "urlopen", lambda url, timeout: _resp({"beans": []})
    )
    assert not check_hdfs("http://nn:9870").ok


def test_health_without_flag_makes_no_network_call(monkeypatch, capsys):
    def fail(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr("retailpulse.pipeline.check_hdfs", fail)
    assert main(["health"]) == 0
    assert "hdfs:" not in capsys.readouterr().out


def test_health_hdfs_flag_failure_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(
        "retailpulse.pipeline.check_hdfs", lambda url: HdfsStatus(False, "down")
    )
    assert main(["health", "--hdfs"]) == 1
    assert "hdfs: ERROR down" in capsys.readouterr().out


def test_health_hdfs_flag_success(monkeypatch, capsys):
    monkeypatch.setattr("retailpulse.pipeline.check_hdfs", lambda url: HdfsStatus(True, "fine"))
    assert main(["health", "--hdfs"]) == 0
    assert "hdfs: OK fine" in capsys.readouterr().out
