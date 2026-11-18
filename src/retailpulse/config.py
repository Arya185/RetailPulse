"""Configuration read from environment variables (optionally via a local .env)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PREFIX = "RETAILPULSE_"


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("data")
    hdfs_url: str = "http://localhost:9870"
    hdfs_user: str = "hadoop"
    hdfs_base_path: str = "/retailpulse"
    hive_host: str = "localhost"
    hive_port: int = 10000
    hive_database: str = "retailpulse"
    hive_container: str = "retailpulse-hive-1"  # the existing container whose Beeline is used
    hive_timeout: int = 300  # seconds allowed for one dashboard load from Hive

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Build settings from `env`, or from os.environ after loading a local .env."""
        if env is None:
            load_dotenv()
            env = os.environ
        d = cls()
        try:
            port = int(env.get(PREFIX + "HIVE_PORT", d.hive_port))
        except ValueError as exc:
            raise ValueError(f"{PREFIX}HIVE_PORT must be an integer") from exc
        try:
            timeout = int(env.get(PREFIX + "HIVE_TIMEOUT", d.hive_timeout))
        except ValueError as exc:
            raise ValueError(f"{PREFIX}HIVE_TIMEOUT must be an integer") from exc
        if timeout < 1:
            raise ValueError(f"{PREFIX}HIVE_TIMEOUT must be at least 1 second")
        return cls(
            data_dir=Path(env.get(PREFIX + "DATA_DIR", str(d.data_dir))),
            hdfs_url=env.get(PREFIX + "HDFS_URL", d.hdfs_url),
            hdfs_user=env.get(PREFIX + "HDFS_USER", d.hdfs_user),
            hdfs_base_path=env.get(PREFIX + "HDFS_BASE_PATH", d.hdfs_base_path),
            hive_host=env.get(PREFIX + "HIVE_HOST", d.hive_host),
            hive_port=port,
            hive_database=env.get(PREFIX + "HIVE_DATABASE", d.hive_database),
            hive_container=env.get(PREFIX + "HIVE_CONTAINER", d.hive_container),
            hive_timeout=timeout,
        )
