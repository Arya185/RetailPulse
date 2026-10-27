# Dashboard

A local Streamlit app for exploring the **Python reference baseline**: results computed by the
project's pandas reference code from the cleaned UCI Online Retail CSV. **It is not Hive
output.** Hive and HDFS have not produced any figure shown. The separate Hive-versus-Python
comparison (`retailpulse hive compare`) is documented in [hive.md](hive.md).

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

## Data lineage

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
| Data provenance | Source dataset and hash, generation time, export hashes, row counts and recorded checks |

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

## Source freshness

The Data provenance tab has a **Check source freshness** button. It hashes the cleaned CSV
once and compares the result with the manifest. It never runs automatically because the file is
large. If the file has changed, regenerate the exports with `make reference` and press Reload
data.

## Limitations

- Only the Python reference baseline is shown; the dashboard does not display Hive results or the
  comparison. That comparison checks Hive against this project's own reference contract (not an
  independent oracle) and ran on a single-node, one-DataNode setup; see [hive.md](hive.md).
- The dashboard reads exported files, so it cannot filter by date, product or customer beyond the
  tables above.
- It depends on Streamlit (and its bundled Altair); Plotly is not used.
- Tests use Streamlit's headless `AppTest`; they do not render a browser.

## Tests

```bash
.venv/bin/python -m pytest tests/unit/test_dashboard_data.py tests/unit/test_dashboard_app.py
```

The app tests build synthetic exports in a temporary directory and never modify the real ones.
