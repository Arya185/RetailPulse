-- Reconciliation checks, batch 3 of 8. EXECUTED on Hive 4.1.0; all its checks passed
-- in the verified run (docs/hive.md).
-- Topic: customer, text and parse checks (typed table).
-- One row per check, (check_name, actual). Reads: retail_transactions.
--
-- Required variable: db
--
-- The single-query version (reconciliation.hql) failed on Hive 4.1.0 / Tez with "Counters limit
-- exceeded: Too many counters: 121 max=120" because all 27 checks formed one DAG. This batch is
-- one of 8 small queries; each check's SQL is copied unchanged from that file (only the first
-- branch gains the column aliases a UNION needs). A batch yields only its own rows: run all 8 in
-- order and join the outputs under ONE header (see docs/hive.md).
--
-- No expected value appears in this file. Expected values come from
-- retailpulse.hive_contract.expected_values() and are compared with the combined result.
--
--   beeline -u jdbc:hive2://HOST:PORT --hivevar db=retailpulse --silent=true \
--           --outputformat=tsv2 -f hql/checks/reconciliation_03_text_and_parse.hql

SELECT check_name, actual
FROM (
  SELECT 'missing_customer_rows' AS check_name, CAST(COUNT(*) AS STRING) AS actual
  FROM ${hivevar:db}.retail_transactions WHERE is_missing_customer
  UNION ALL
  SELECT 'description_rows_with_comma', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE description LIKE '%,%'
  UNION ALL
  SELECT 'description_rows_with_quote', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE description LIKE '%"%'
  UNION ALL
  SELECT 'unparsed_numeric_or_date_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions
  WHERE source_row IS NULL OR quantity IS NULL OR invoice_ts IS NULL
     OR unit_price IS NULL OR line_revenue IS NULL
  UNION ALL
  SELECT 'unparsed_boolean_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions
  WHERE is_cancellation IS NULL OR is_negative_quantity IS NULL OR is_nonpositive_price IS NULL
     OR is_missing_description IS NULL OR is_missing_customer IS NULL OR is_valid_sale IS NULL
) checks
ORDER BY check_name;
