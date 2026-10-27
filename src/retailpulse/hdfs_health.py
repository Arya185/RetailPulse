"""Optional HDFS connectivity check via the NameNode HTTP JMX endpoint (stdlib only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

JMX_QUERY = "/jmx?qry=Hadoop:service=NameNode,name=FSNamesystemState"


@dataclass(frozen=True)
class HdfsStatus:
    ok: bool
    message: str


def check_hdfs(hdfs_url: str, timeout: float = 3.0) -> HdfsStatus:
    """Return whether the NameNode answers and has at least one live DataNode."""
    url = hdfs_url.rstrip("/") + JMX_QUERY
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (config URL)
            beans = json.load(resp).get("beans", [])
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return HdfsStatus(
            False,
            f"NameNode unreachable at {hdfs_url} ({exc}). "
            "Start it with: docker compose -f docker/docker-compose.yml up -d",
        )
    except ValueError as exc:
        return HdfsStatus(False, f"Unexpected response from {hdfs_url}: {exc}")
    if not beans:
        return HdfsStatus(False, f"NameNode at {hdfs_url} returned no FSNamesystemState bean")
    live = beans[0].get("NumLiveDataNodes", 0)
    if live < 1:
        return HdfsStatus(False, "NameNode is up but has 0 live DataNodes; check datanode logs")
    return HdfsStatus(True, f"NameNode up, {live} live DataNode(s)")
