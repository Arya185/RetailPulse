-- RetailPulse Hive warehouse, step 2 of 3 (see docs/hive.md).
-- EXECUTED on Hive 4.1.0 (local Docker, one node, one DataNode): the external table over
-- /retailpulse/clean returned 536,641 data rows, so the header line was skipped.
--
-- Required variables (beeline --hivevar db=retailpulse --hivevar clean_dir=/retailpulse/clean)
--   db         database created by 01_database.hql
--   clean_dir  HDFS DIRECTORY holding only online_retail_clean.csv (an external table reads a
--              directory, not a single file)
--
-- Source: data/processed/online_retail_clean.csv written by `retailpulse data clean`.
-- The column list below is that file's header, in order (17 columns).
--
-- CSV parsing (inspected facts about the real file):
--   * UTF-8, comma separated, one header row, \n line endings; no tabs, carriage returns or
--     backslashes anywhere.
--   * Text containing a comma or a double quote is wrapped in double quotes, and an embedded
--     quote is doubled ("RECORD FRAME 7"" SINGLE SIZE"). OpenCSVSerde is used for this;
--     LazySimpleSerDe cannot parse quoted commas.
--   * An empty field means "missing" (customer_id, description).
--   * Booleans are written as the exact words True / False. Dates are 'yyyy-MM-dd HH:mm:ss'.
--   * OpenCSVSerde returns every column as STRING; typing happens in 03_transactions.hql.
--
-- VERIFIED on Hive 4.1.0: skip.header.line.count is honoured with OpenCSVSerde (the first record
-- starts at byte offset 239, the length of the header line). Sampled rows source_row 111 and 255
-- (commas) and 873 and 1408 (doubled quotes) matched the CSV in all 17 fields, so a doubled
-- quote is read back as one quote. The 'escapeChar' setting did no harm on this data (it has no
-- backslash). The raw_rows check (batch 1 in hql/checks) passed; the comma and quote counts are
-- checked on the typed table (batch 3).

CREATE EXTERNAL TABLE IF NOT EXISTS ${hivevar:db}.retail_raw_csv (
  source_row             STRING,
  invoice_no             STRING,
  stock_code             STRING,
  description            STRING,
  quantity               STRING,
  invoice_date           STRING,
  unit_price             STRING,
  customer_id            STRING,
  country                STRING,
  line_revenue           STRING,
  invoice_type           STRING,
  is_cancellation        STRING,
  is_negative_quantity   STRING,
  is_nonpositive_price   STRING,
  is_missing_description STRING,
  is_missing_customer    STRING,
  is_valid_sale          STRING
)
ROW FORMAT SERDE 'org.apache.hadoop.hive.serde2.OpenCSVSerde'
WITH SERDEPROPERTIES (
  'separatorChar' = ',',
  'quoteChar'     = '"',
  'escapeChar'    = '\\'
)
STORED AS TEXTFILE
LOCATION '${hivevar:clean_dir}'
TBLPROPERTIES ('skip.header.line.count' = '1');
