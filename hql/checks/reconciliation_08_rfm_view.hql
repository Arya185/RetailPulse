-- Reconciliation checks, batch 8 of 8. EXECUTED on Hive 4.1.0; all its checks passed
-- in the verified run (docs/hive.md).
-- Topic: RFM view totals.
-- One row per check, (check_name, actual). Reads: v_customer_rfm.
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
--           --outputformat=tsv2 -f hql/checks/reconciliation_08_rfm_view.hql

SELECT check_name, actual
FROM (
  SELECT 'rfm_customers' AS check_name, CAST(COUNT(*) AS STRING) AS actual
  FROM ${hivevar:db}.v_customer_rfm
  UNION ALL
  SELECT 'rfm_monetary_total', CAST(SUM(monetary) AS STRING)
  FROM ${hivevar:db}.v_customer_rfm
) checks
ORDER BY check_name;
