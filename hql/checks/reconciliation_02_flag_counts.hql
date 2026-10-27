-- Reconciliation checks, batch 2 of 8. EXECUTED on Hive 4.1.0; all its checks passed
-- in the verified run (docs/hive.md).
-- Topic: flag counts (typed table).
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
--           --outputformat=tsv2 -f hql/checks/reconciliation_02_flag_counts.hql

SELECT check_name, actual
FROM (
  SELECT 'cancellation_rows' AS check_name, CAST(COUNT(*) AS STRING) AS actual
  FROM ${hivevar:db}.retail_transactions WHERE is_cancellation
  UNION ALL
  SELECT 'adjustment_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE invoice_type = 'adjustment'
  UNION ALL
  SELECT 'negative_quantity_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE is_negative_quantity
  UNION ALL
  SELECT 'nonpositive_price_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE is_nonpositive_price
  UNION ALL
  SELECT 'missing_description_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE is_missing_description
) checks
ORDER BY check_name;
