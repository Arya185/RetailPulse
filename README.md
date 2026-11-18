# RetailPulse

RetailPulse is a Big Data Analytics project on the UCI Online Retail dataset (ID 352). It cleans a
messy transaction log under an explicit data-quality policy, computes revenue analytics in Python,
stores the cleaned data in HDFS, reproduces the same analytics with Hive, and checks the Hive
results against the Python implementation. A Streamlit dashboard shows live Hive query results, and
falls back, visibly labelled, to the Python results when Hive is unavailable.

**The problem.** Transaction data contains cancellations, adjustments, duplicates, missing customer
ids and negative quantities. Analytics on it are only trustworthy if the rules are explicit and the
results can be checked. This project defines those rules once, implements them twice (pandas and
HiveQL), and reconciles the two.

## Key features

- **Ingestion and cleaning:** download from the official UCI host only, deterministic cleaning that
  flags rather than silently drops (rows are rejected only for missing keys, unparseable values or
  exact duplicates), and re-validation of the outputs. See
  [docs/data-quality.md](docs/data-quality.md).
- **Python reference analytics:** monthly revenue, country sales, top products and customer RFM
  scores, using exact decimal money and written as deterministic CSV exports with a SHA-256
  manifest and recorded validation checks.
- **Hadoop/HDFS:** a NameNode and DataNode image built from the official Apache Hadoop 3.4.3
  release, run with Docker Compose.
- **Hive analytics:** Hive 4.1.0 (HiveServer2) with a raw CSV table, a typed ORC table, four
  analytics views, four exports and 27 reconciliation checks (`hql/`).
- **Reconciliation:** `retailpulse hive compare` compares the Hive exports and checks with the
  reference exports, with exact decimal comparison and row-level mismatch reports.
- **Dashboard:** a local Streamlit app that queries the running HiveServer2 ("Data source: Live
  Hive") and, if Hive is unavailable or you choose it, shows the verified Python reference
  exports under an explicit "Python reference baseline" label.

## Architecture

```mermaid
flowchart LR
    subgraph PY["Python, local"]
        SRC["UCI Online Retail<br/>(xlsx)"] --> CLEAN["Ingestion + cleaning<br/>retailpulse data ..."]
        CLEAN --> CSV["Cleaned CSV +<br/>quality_report.json"]
        CSV --> REF["Python reference analytics<br/>retailpulse analytics export-reference"]
        REF --> EXP["Reference exports + manifest<br/>data/reference/"]
        EXP -.->|"labelled fallback"| DASH["Streamlit dashboard<br/>(live Hive, or labelled<br/>Python fallback)"]
    end
    subgraph DK["Docker, single node, arm64"]
        HDFS[("HDFS<br/>NameNode + DataNode")] --> HIVE["Hive 4.1.0<br/>raw, ORC, views"]
        HIVE --> HEXP["Hive exports +<br/>27 checks, data/hive/"]
    end
    HIVE -->|"read-only queries<br/>(Beeline)"| DASH
    CSV -->|"upload"| HDFS
    HEXP --> CMP["retailpulse hive compare"]
    EXP -->|"expected values"| CMP
    CSV -->|"expected values"| CMP
    CMP --> RES["PASS / FAIL report"]
```

By default the dashboard runs five read-only queries against Hive (`localhost:10000`) and says
"Data source: Live Hive" with the time of the last refresh. It reads `data/reference/` only when you
select the Python reference baseline or when Hive can not be reached; it then shows a "(fallback)"
banner and those figures are not Hive results. See [docs/dashboard.md](docs/dashboard.md) and
[docs/operations.md](docs/operations.md).

## Technology stack

| Layer | Technology (as configured or verified) |
|---|---|
| Language and tooling | Python 3.12 (`>=3.12,<3.13`; verified 3.12.2), uv 0.11.7 |
| Processing | pandas 2.3.3, openpyxl 3.1.5, python-dotenv 1.2.4 (optional `parquet` extra: pyarrow) |
| Dashboard | Streamlit 1.66.1 (`>=1.66,<2`), Altair 6.3.0 (bundled with Streamlit) |
| Storage | Apache Hadoop/HDFS 3.4.3 (official aarch64 binary on `eclipse-temurin:11.0.31_11-jre-jammy`) |
| Query | Apache Hive 4.1.0 (`apache/hive` image pinned by digest; Java 17, Hadoop 3.4.1 client, Tez local mode, embedded Derby) |
| Containers | Docker Engine and Compose (verified with Docker 29.9.2 on arm64) |
| Quality | pytest 8.4.2, Ruff 0.17.3 |

## Repository structure

```
src/retailpulse/      CLI, ingestion, preprocessing, analytics (reference + export),
                      dashboard data layer, Hive contract/comparator
dashboard/app.py      Streamlit dashboard
hql/                  HiveQL: 01-03 setup, analytics/ views, export/ queries, checks/ (27 checks)
docker/               docker-compose.yml, stack.sh (start/stop), Hadoop image (Dockerfile, fetch.sh), config
docs/                 data-quality.md, dashboard.md, hive.md, operations.md
tests/unit/           unit tests (pytest); tests/integration/ offline chain tests and optional live-Hive tests
data/                 generated data and evidence (ignored by .gitignore; tracked exceptions: .gitkeep files,
                      data/reference/manifest.json and 65 allow-listed data/hive/ evidence files)
Makefile, pyproject.toml, .env.example, .streamlit/config.toml
```

## Prerequisites and environment constraints

- **Python side:** Python 3.12 and [uv](https://docs.astral.sh/uv/) (if `uv` is not on your PATH it
  is usually at `~/.local/bin/uv`). Downloading the dataset needs network access to the UCI archive.
- **Hadoop/Hive side (optional):** an **arm64 host** (the stack was run on an Apple-silicon Mac) with
  Docker running, about 4 GB of memory for the Docker VM (the three service limits add up to
  3.3 GiB), several GB of free disk, and `bash`, `curl` and `shasum` for the archive download.
  Everything in `docker/` is configured for `linux/arm64`; no other architecture is configured or
  tested.

## Installation and setup

```bash
make setup                         # uv venv (Python 3.12) + dev and dashboard dependencies
source .venv/bin/activate          # or prefix commands with .venv/bin/
make health                        # prints the resolved local configuration
```

Settings come from environment variables, optionally from a local `.env`
(copy [.env.example](.env.example); never commit `.env`). The variables are
`RETAILPULSE_DATA_DIR`, `RETAILPULSE_HDFS_URL`, `RETAILPULSE_HDFS_USER`,
`RETAILPULSE_HDFS_BASE_PATH`, `RETAILPULSE_HIVE_HOST`, `RETAILPULSE_HIVE_PORT` and
`RETAILPULSE_HIVE_DATABASE`.

## Running the Python pipeline

```bash
retailpulse data download          # official UCI archive -> data/raw/   (--force, --timeout SECONDS)
retailpulse data inspect           # raw files, manifest and workbook structure
retailpulse data clean             # -> data/interim/ and data/processed/
                                   #    (--input PATH, --keep-duplicates, --parquet)
retailpulse data validate          # re-check the processed outputs against the schema
```

For this dataset the cleaning step reads 541,909 rows, rejects 5,268 exact duplicates (the only
rejection reason that occurred) and writes 536,641 rows, of which 524,877 are valid sales.

## Running reference analytics and exports

```bash
retailpulse analytics export-reference   # or: make reference
                                         # (--input CSV, --output-dir DIR)
```

This writes `monthly_revenue.csv`, `country_sales.csv`, `top_products.csv` and `customer_rfm.csv`
plus `manifest.json` (hashes, row counts and 15 recorded validation checks) to `data/reference/`.
Regenerating from the same input gives byte-identical CSVs; only `manifest.json` carries a
generation timestamp.

## Launching the dashboard

```bash
make dashboard                     # streamlit run dashboard/app.py
```

The app listens on 127.0.0.1 only and sends no usage statistics (`.streamlit/config.toml`). It has
six tabs (Overview, Monthly, Countries, Products, Customers (RFM), Data provenance) and verifies the
reference exports against their manifest before showing anything. Run the `data` steps and
`make reference` first. See
[docs/dashboard.md](docs/dashboard.md).

## Running Hadoop/HDFS and Hive

The Hadoop archive is not in Git, so `docker compose up` alone does not work on a fresh clone. The
first-time setup is:

```bash
bash docker/hadoop/fetch.sh                                        # fetch the archive, verify SHA-512
docker compose -f docker/docker-compose.yml build namenode         # build the Hadoop image
```

Then start `namenode`, `datanode` and `hive` one at a time, upload the cleaned CSV to HDFS, run the
scripts in `hql/`, and compare the results with `retailpulse hive compare`. Readiness checks,
the exact commands, the evidence files and the caveats are in
[docs/hive.md](docs/hive.md#fresh-clone-prepare-hadoop-before-starting-compose). That setup was
written from the scripts and has not been re-run from a clean clone. `retailpulse health --hdfs`
checks that the NameNode is reachable once the stack is up.

## Data-quality validation

Cleaning keeps cancellations, adjustments, negative quantities, non-positive prices and rows
without a customer id as flagged rows, never imputes customers, and defines a valid sale as an
ordinary sale with quantity and unit price above zero. `retailpulse data validate` re-checks the
outputs, and the reference export records its own reconciliation checks (for example, monthly,
country and product revenue each sum to the valid-sale revenue). The full policy is in
[docs/data-quality.md](docs/data-quality.md).

## Testing and linting

```bash
make test                          # python -m pytest tests/unit
make lint                          # ruff check .
```

`make test` runs the unit tests, which never need Docker, Hive or HDFS. Tests that read the real
reference exports skip when the ignored export CSVs are absent (create them with `make reference`).
`make test` does not run `tests/integration/`; use `.venv/bin/python -m pytest tests` for the whole
suite. The offline integration tests need no Docker. The live-Hive tests
(`tests/integration/test_live_hive.py`) are skipped by default and run only with
`RETAILPULSE_LIVE_HIVE=1` and a reachable HiveServer2.

## Starting and stopping the Hadoop and Hive containers

```bash
docker/stack.sh status     # read-only
docker/stack.sh start      # existing containers only: namenode, datanode, then hive
docker/stack.sh stop       # hive first, then datanode, then namenode
```

**Do not recreate the Hive container** (`docker compose up` after a change, `down`, `rm`,
`--force-recreate`): the Hive metastore is an embedded Derby database inside that container with no
volume, and recreating the container deletes it (the HDFS data survives, the tables and views do
not). Never remove the volumes `hdfs-name` and `hdfs-data`. Details, the one-time creation steps
and proposed hardening are in [docs/hive.md](docs/hive.md).

**Backups.** `data/hive_backups/` holds local, Git-ignored copies: replaced canonical exports, a copy of
the Derby metastore taken from the stopped container, and an archived live Hive run. Keep at least
one verified copy of the metastore before any container change; each backup folder has a SHA-256
list to check it with.

## Generated outputs and artifacts

All of the following are generated locally and ignored by `.gitignore`, with an explicit allow-list for
two exceptions that stay tracked: `data/reference/manifest.json` and the historical Hive evidence under
`data/hive/` (65 files from the 2026-10-27 run; see `docs/hive.md`). New files there, such as
`comparison_report.json`, stay ignored.

| Path | Content |
|---|---|
| `data/raw/` | downloaded archive, workbook, manifest |
| `data/interim/`, `data/processed/` | standardized rows, cleaned and rejected CSV, `quality_report.json`, `schema.json` |
| `data/reference/` | Python reference exports and `manifest.json` |
| `data/hive/` | Hive exports, reconciliation outputs and comparison reports from a Hive run |
| `docker/hadoop/dist/` | the downloaded Hadoop archive (517 MB) |

## Limitations, reproducibility and known constraints

- **Verification scope:** `retailpulse hive compare` passed for all four exports and for 27 of 27
  reconciliation checks (run as eight smaller queries; the single combined query exceeded a Tez
  counter limit). The expected values come from this project's own Python reference contract, so
  this shows consistency with the Python baseline, not independent external validation.
- **Not a production cluster:** a single node with one DataNode on a laptop, about 75 MB of data.
  It demonstrates the pipeline and its verification, not scalability or performance; no benchmark
  was run.
- **Security:** HDFS uses simple authentication and the ports are bound to localhost. It is for local
  development only.
- **Replication:** HDFS reports HEALTHY with no missing or corrupt blocks, but the Hive-written ORC
  file is under-replicated because it requests three replicas on one DataNode.
- **Fragile settings:** the HDFS proxy-user rule depends on the Docker subnet, and the embedded Hive
  metastore is lost if the Hive container is recreated (details in `docs/hive.md`).
- **Dashboard:** it shows live Hive results when HiveServer2 answers and the labelled Python
  reference otherwise; a Hive load takes about 20 to 30 s. Money is shown without a currency symbol
  because the source does not state the currency.
- **Formatting:** `make lint` runs `ruff check`; `ruff format --check` currently reports formatting
  differences in some existing files.

## Documentation

- [docs/data-quality.md](docs/data-quality.md): ingestion pipeline and quality policy
- [docs/dashboard.md](docs/dashboard.md): dashboard guide and how to read the numbers
- [docs/hive.md](docs/hive.md): Hadoop/Hive setup, workflow, evidence, comparison and limits
