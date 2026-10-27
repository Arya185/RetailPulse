-- RetailPulse Hive warehouse, step 3 of 3 (see docs/hive.md).
-- EXECUTED on Hive 4.1.0 (local Docker, one node, one DataNode): the table holds 536,641 rows,
-- the same count as the raw table and the quality report, in one ORC file. The typed numeric,
-- timestamp and boolean columns had no NULLs; NULL descriptions (1,454) and customers (135,037)
-- equal the quality-report counts. Hive 4 reports the table as EXTERNAL (translated from
-- managed, with purge), still under the warehouse directory.
--
-- Required variable: db
--
-- The canonical transaction table: every cleaned row (536,641 in the current dataset, taken
-- from the quality report, never hard-coded here), typed. All analytics are views on this table.
--
-- Column types:
--   source_row      INT            worksheet row of the original record
--   quantity        INT            range seen in the data: -80,995 .. 80,995
--   invoice_ts      TIMESTAMP      CSV column invoice_date, text 'yyyy-MM-dd HH:mm:ss'
--   unit_price      DECIMAL(12,3)  at most 3 decimals in the data; kept for completeness
--   line_revenue    DECIMAL(14,2)  authoritative revenue, stored with exactly 2 decimals by the
--                                  cleaning step; analytics sum this column, never
--                                  quantity * unit_price. Largest magnitude seen: 168,469.60
--   flags           BOOLEAN        parsed from the exact words 'True' / 'False'
--
-- Null handling:
--   * description, customer_id: an empty field becomes NULL (customers are never imputed).
--   * country: an empty field becomes NULL; analytics report it as '(missing)'.
--   * A value that cannot be parsed becomes NULL; the checks unparsed_numeric_or_date_rows and
--     unparsed_boolean_rows must both be 0. Booleans are NOT converted with CAST, because the
--     behaviour of CAST('True' AS BOOLEAN) is not relied on.
--
-- Row policy (identical to the Python reference; see docs/data-quality.md):
--   * Nothing is filtered out here. Cancellations (invoice 'C...'), adjustments ('A...'),
--     negative quantities, non-positive prices and unknown customers all stay as rows with flags.
--   * is_valid_sale is the cleaning step's flag and the only definition of a valid sale used by
--     the views. It is read from the file, not recomputed.
--
-- Idempotent: the table is created if missing and rewritten with INSERT OVERWRITE, so rerunning
-- never duplicates rows. Not partitioned: 13 months and about 75 MB do not need it.

CREATE TABLE IF NOT EXISTS ${hivevar:db}.retail_transactions (
  source_row             INT,
  invoice_no             STRING,
  stock_code             STRING,
  description            STRING,
  quantity               INT,
  invoice_ts             TIMESTAMP,
  unit_price             DECIMAL(12,3),
  customer_id            STRING,
  country                STRING,
  line_revenue           DECIMAL(14,2),
  invoice_type           STRING,
  is_cancellation        BOOLEAN,
  is_negative_quantity   BOOLEAN,
  is_nonpositive_price   BOOLEAN,
  is_missing_description BOOLEAN,
  is_missing_customer    BOOLEAN,
  is_valid_sale          BOOLEAN
)
STORED AS ORC;

INSERT OVERWRITE TABLE ${hivevar:db}.retail_transactions
SELECT
  CAST(source_row AS INT),
  invoice_no,
  stock_code,
  CASE WHEN description IS NULL OR description = '' THEN NULL ELSE description END,
  CAST(quantity AS INT),
  CAST(invoice_date AS TIMESTAMP),
  CAST(unit_price AS DECIMAL(12,3)),
  CASE WHEN customer_id IS NULL OR customer_id = '' THEN NULL ELSE customer_id END,
  CASE WHEN country IS NULL OR country = '' THEN NULL ELSE country END,
  CAST(line_revenue AS DECIMAL(14,2)),
  invoice_type,
  CASE WHEN is_cancellation = 'True' THEN true WHEN is_cancellation = 'False' THEN false END,
  CASE WHEN is_negative_quantity = 'True' THEN true WHEN is_negative_quantity = 'False' THEN false END,
  CASE WHEN is_nonpositive_price = 'True' THEN true WHEN is_nonpositive_price = 'False' THEN false END,
  CASE WHEN is_missing_description = 'True' THEN true WHEN is_missing_description = 'False' THEN false END,
  CASE WHEN is_missing_customer = 'True' THEN true WHEN is_missing_customer = 'False' THEN false END,
  CASE WHEN is_valid_sale = 'True' THEN true WHEN is_valid_sale = 'False' THEN false END
FROM ${hivevar:db}.retail_raw_csv;
