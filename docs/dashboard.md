# Dashboard

A local Streamlit app for exploring the UCI Online Retail results. It has two data sources and
always says which one it is showing:

- **Live Hive** (the default): the figures are the results of read-only queries run against the
  running HiveServer2 (see "Data source" below).
- **Python reference baseline**: results computed by the project's pandas reference code from the
  cleaned CSV and exported to `data/reference/`. **These are not Hive output.** It is used when you
  choose it in the sidebar, and, visibly labelled "(fallback)", when Hive can not be reached.

The Hive-versus-Python comparison (`retailpulse hive compare`) is documented in
[hive.md](hive.md); the dashboard does not run it.

## Setup and run

```bash
make setup                 # installs the dev and dashboard extras (Python 3.12 venv)
make reference             # writes data/reference/ (needs `retailpulse data clean` first)
make dashboard             # streamlit run dashboard/app.py
```

Run from the project root. The app binds to `127.0.0.1` and does not send usage statistics
(`.streamlit/config.toml`). If `uv` is not on your PATH it is usually at `~/.local/bin/uv`.

The reference directory is `<data dir>/reference`. The data dir comes from `RETAILPULSE_DATA_DIR`
(default `data`); a relative value is resolved against the project root, not the current
directory.

## Data source: live Hive, with a labelled Python fallback

**Live Hive.** On start the dashboard runs one Beeline session against the existing HiveServer2 and
executes five read-only queries: the four `hql/export/*.hql` files that produced the verified
exports (they select from the views `v_monthly_revenue`, `v_country_sales`, `v_top_products` and
`v_customer_rfm`, which carry the revenue, date, product and RFM rules) and one summary query over
`retailpulse.retail_transactions` (row count, valid-sale rows, units, revenue and the RFM snapshot
day). Nothing is written to Hive. The results go through the same strict parsers and cross-table
checks as the Python exports and feed the same charts, so no figure is recalculated: the RFM scores
are the ones Hive's `v_customer_rfm` returns. The header then reads **"Data source: Live Hive"** with
the time of the last refresh, the sidebar shows "Live Hive connected" and the Data provenance tab
lists the queries, views, row counts and the checks applied. The Python reference files are not
read in this mode.

| Section | Hive result set used |
|---|---|
| Overview | summary query; `v_monthly_revenue`, `v_country_sales`, `v_top_products`, `v_customer_rfm` (key figures, charts) |
| Monthly | `hql/export/monthly_revenue.hql` (`v_monthly_revenue`) |
| Countries | `hql/export/country_sales.hql` (`v_country_sales`) |
| Products | `hql/export/top_products.hql` (`v_top_products`) |
| Customers (RFM) | `hql/export/customer_rfm.hql` (`v_customer_rfm`; scores are Hive's) |
| Data provenance | the connection, database, tables, queries, row counts and load checks |

**Connection.** The queries run through Beeline: a host `beeline` if one is on the PATH, otherwise
the Beeline inside the existing `retailpulse-hive-1` container (`docker exec -i`; nothing is created,
started or removed). HiveServer2 uses simple authentication, so there is no password; the user is
`RETAILPULSE_HDFS_USER` (default `hadoop`). Settings: `RETAILPULSE_HIVE_HOST`/`_PORT` (the published
port, `localhost:10000`, is probed first so a stopped stack fails in seconds),
`RETAILPULSE_HIVE_DATABASE`, `RETAILPULSE_HIVE_CONTAINER` (default `retailpulse-hive-1`) and
`RETAILPULSE_HIVE_TIMEOUT` (seconds for one load, default 300). A load takes about 20 to 30 s.

**Refresh.** The result is cached, failures included, so clicking around does not reconnect. Press
**Refresh from Hive** (sidebar) to query again; the "Last refresh" time changes.

**When Hive is unavailable.** The dashboard does not pretend to be live. It says why (port closed,
container missing, query error, timeout, unusable result), then shows the Python reference baseline
under the banner **"Data source: Python reference baseline (fallback)... These figures are not Hive
query results"**, with "Hive unavailable" in the sidebar and a **Retry Hive connection** button.
Start the stack with `docker/stack.sh start` ([operations.md](operations.md)) and retry. If the
Python exports are missing as well, both problems are shown. You can also select **Python reference
baseline** in the sidebar (or set `RETAILPULSE_DASHBOARD_SOURCE=python` to make it the default) to use
the exports on purpose; no Hive query is made then.

**Fallback versus live.** The Python figures come from the cleaned CSV by pandas; the live figures
come from Hive's tables. On 2026-11-17 the two agreed exactly on every row of all four result sets
and on the summary figures (see [hive.md](hive.md)), but that is a cross-check of two
implementations of the same rules, not an independent validation, and the dashboard does not repeat
it.

## Data lineage (Python reference baseline)

```
retailpulse data download   -> data/raw/                      (UCI archive + workbook, manifest)
retailpulse data clean      -> data/processed/online_retail_clean.csv, quality_report.json
retailpulse analytics export-reference
                            -> data/reference/*.csv + manifest.json
dashboard/app.py            -> reads data/reference/ via retailpulse.dashboard_data
```

Before anything is shown, `retailpulse.dashboard_data.load_reference` checks the manifest
structure and recorded validation checks, every file's SHA-256, header, field counts and row
counts, strictly parses every cell, and confirms that the monthly, country and product revenue
totals equal the manifest's valid-sale revenue. A problem is shown as a message with the
command to regenerate the exports; the app does not crash.

Money is held as exact `Decimal` text. Floating point is used only for chart geometry.
Results are cached per session and re-verified when the export files change or when you press
**Reload data**.

## What each tab shows

| Tab | Content |
|---|---|
| Overview | Valid-sale revenue, valid rows, valid units, known customers, customer-attributed and unattributed revenue |
| Monthly | Gross revenue, invoice and unit charts, full monthly table, partial-month warning |
| Countries | Top-country chart and the full sortable table with revenue share (%) |
| Products | Ranked table and chart with a filter for alphabetic-only stock codes, and search |
| Customers (RFM) | R, F and M score distributions, an R by F matrix, and a searchable customer table |
| Data provenance | Live Hive: connection, database, tables, queries, row counts, load checks. Python baseline: source dataset and hash, generation time, export hashes, row counts and recorded checks |

## How to read the numbers

- **Currency:** the source does not state it, so no currency symbol is shown.
- **Valid sale:** an ordinary sale (not a cancellation or adjustment) with quantity > 0 and unit
  price > 0. Gross revenue sums only these rows.
- **Unattributed revenue** is *derived*, not exported: manifest valid-sale revenue minus the
  revenue attributed to known customers. It is the revenue of rows with no customer id and is
  never assigned to a customer.
- **Partial month:** the last month in the data (for the UCI data, December 2011) does not cover
  the whole month. Its totals are not comparable with complete months.
- **Cancellations** are reported separately, in the month of the cancellation row. "Gross +
  cancellations" is plain addition, **not** net revenue: cancellations are not linked to the
  invoices they reverse.
- **Revenue share (%)** is 0-100 and rounded to 4 decimals in the export, so shares may not add
  up to exactly 100.
- **Alphabetic-only stock codes** (for example postage-type codes) are included by default. The
  flag only means the code is ASCII letters; it does not classify the item as a non-product.
- **RFM:** recency is days since the latest valid sale relative to the snapshot date (lower is
  better, so R score 5 is most recent); frequency is distinct valid invoices; monetary is valid
  revenue without netting cancellations. Scores 1-5 come from the share of customers with a
  strictly worse value, and equal values share a score, so groups can be unequal. **No customer
  segments are defined.**

  The score is `1 + floor(5 * strictly_worse / n)` in integer arithmetic (`rank_score` in
  `src/retailpulse/analytics/reference.py`), pinned by `tests/unit/test_rfm_boundaries.py`. The rule
  has **open questions that are not resolved and were deliberately not changed**:
  1. *Exact 20% boundary.* A customer with exactly 20%, 40%, 60% or 80% of customers strictly
     worse moves up to the next score (n = 10 gives 1,1,2,2,3,3,4,4,5,5). Wording such as "more
     than 20%" would put them one score lower; the documentation does not say which is intended.
  2. *Tie groups.* Equal values share the score of the group's lower edge, so a tie group that
     straddles a boundary can leave a score level unused (n = 3 gives 1,2,4), and a lone customer or
     an all-equal population scores 1 even though they are also the best.
  3. *Customer ids ending in `.0`.* The cleaner strips a trailing `.0`, so "123.0" and "123" become
     one customer. This is recorded as current behaviour, not a validated rule.

  There is no independent external reference for this scoring (it is a project-defined rank-share
  scheme, not a standard quintile). Agreement between Python and Hive shows two implementations of
  the same rule are consistent, not that the rule is externally validated.

## Source freshness

The Data provenance tab has a **Check source freshness** button. It hashes the cleaned CSV
once and compares the result with the manifest. It never runs automatically because the file is
large. If the file has changed, regenerate the exports with `make reference` and press Reload
data.

## Limitations

- The dashboard does not run the 27 reconciliation checks or the Hive-versus-Python comparison
  (use `retailpulse hive compare`). That comparison checks Hive against this project's own
  reference contract (not an independent oracle) and ran on a single-node, one-DataNode setup; see
  [hive.md](hive.md).
- It reads fixed result sets (the four exports and one summary), so it cannot filter by date,
  product or customer beyond the tables above. Each Hive load takes about 20 to 30 s.
- Live mode needs the Hive container reachable from the host (published port `localhost:10000`) and
  either `beeline` on the PATH or the Docker CLI; there is no Python Hive client in the project.
- It depends on Streamlit (and its bundled Altair); Plotly is not used.
- Tests use Streamlit's headless `AppTest`; they do not render a browser.

## Tests

```bash
.venv/bin/python -m pytest tests/unit/test_dashboard_data.py tests/unit/test_dashboard_app.py \
  tests/unit/test_hive_source.py tests/unit/test_dashboard_hive_source.py
```

The app tests build synthetic exports in a temporary directory and never modify the real ones.
The unit tests never reach Hive: the dashboard defaults to the Python baseline there, a guard fails
any test that would query real Hive, and the Hive tests use a fake loader fed with **synthetic**
Beeline output written from a temporary Python fixture. They show the dashboard's behaviour (live
indicator, fallback label, retry, refresh, caching, errors), not that real Hive works. The real
queries run only in `tests/integration/test_live_hive.py` (`RETAILPULSE_LIVE_HIVE=1`): the
dashboard's loader against the Python reference, the 27 checks through the comparator, and the
unmocked app.
