# Data ingestion and quality policy

Source: UCI Online Retail (ID 352), https://archive.ics.uci.edu/dataset/352/online+retail.
UCI publishes no checksum, so `data/raw/manifest.json` records a SHA-256 computed locally
(`checksum_provided_by_source: false`).

## Pipeline

```
retailpulse data download   -> data/raw/online_retail.zip, "Online Retail.xlsx", manifest.json
retailpulse data clean      -> data/interim/online_retail_standardized.csv   (all rows, typed, flagged)
                               data/processed/online_retail_clean.csv        (accepted rows)
                               data/processed/online_retail_rejected.csv     (rows + reject_reason)
                               data/processed/quality_report.json, schema.json
retailpulse data validate   -> re-checks the processed outputs
```

This cleaning step is local single-machine pandas processing; it does not demonstrate distributed
computing. The cleaned CSV is then stored in HDFS and queried by Hive on a single-node local
setup (see [hive.md](hive.md)).

## Column mapping

InvoiceNo→invoice_no, StockCode→stock_code, Description→description, Quantity→quantity,
InvoiceDate→invoice_date, UnitPrice→unit_price, CustomerID→customer_id, Country→country.
Added: `source_row` (worksheet row), `line_revenue`, `invoice_type`, and the flags below.

## Treatment of each quality category

| Category | Treatment |
|---|---|
| Missing invoice no. / stock code | **Rejected** (`missing_invoice_no`, `missing_stock_code`) |
| Unparseable date | **Rejected** (`invalid_date`). Only explicit formats are accepted (`%Y-%m-%d %H:%M:%S`, `%m/%d/%Y %H:%M`) or native Excel datetimes; no guessing. |
| Non-numeric quantity / price | **Rejected** (`invalid_quantity`, `invalid_unit_price`) |
| Exact duplicate (all 8 fields equal) | **Rejected** (`exact_duplicate`), first occurrence kept. Assumption: identical lines are scan/entry duplicates. Disable with `--keep-duplicates`. |
| Cancellation (`InvoiceNo` starts with `C`) | Kept, `is_cancellation`, `invoice_type=cancellation`; not a valid sale |
| Adjustment (`InvoiceNo` starts with `A`) | Kept, `invoice_type=adjustment`; not a valid sale |
| Negative quantity | Kept, `is_negative_quantity`; not a valid sale |
| Price ≤ 0 | Kept, `is_nonpositive_price`; not a valid sale |
| Missing description | Kept, `is_missing_description` (blank text becomes missing) |
| Missing CustomerID | Kept, `is_missing_customer`; **never imputed** |

`is_valid_sale` = `invoice_type == sale` and `quantity > 0` and `unit_price > 0`.

Invoice numbers, stock codes and customer IDs are text, so leading zeros and prefixes survive.
Excel's numeric customer IDs (`17850.0`) are normalised to `17850`.

## Revenue

`line_revenue = round(quantity * unit_price, 2)`. Cancellations and negative quantities give
negative revenue by construction. Revenue analytics should filter on `is_valid_sale`
(gross) or include cancellations explicitly (net). Currency is not stated by the source
(assumed GBP in the dataset description; not verified here).

## Determinism

Rows keep source order, files are written atomically with fixed formats, and the report
contains no timestamps, so identical input gives byte-identical outputs.
