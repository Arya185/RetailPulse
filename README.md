# RetailPulse

Retail intelligence platform on the UCI Online Retail dataset: Python ingestion/validation,
HDFS storage, Hive analytics, Streamlit dashboard.

Status: Phase 1 (foundation) only. No data pipeline, Hive, or dashboard yet.

## Setup

```bash
make setup     # uv venv (Python 3.12) + dev deps
make test
make lint
make health
```

Copy `.env.example` to `.env` to override defaults. Never commit `.env`.
# RetailPulse
