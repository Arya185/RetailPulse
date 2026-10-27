-- Export query for v_customer_rfm. EXECUTED on Hive 4.1.0: its output passed
-- `retailpulse hive compare` against data/reference/customer_rfm.csv (4338 rows, tsv layout).
-- Output columns and order equal data/reference/customer_rfm.csv (RFM_COLUMNS). Rows are ordered
-- by customer_id (plain string order), as in the Python reference.
--
-- Required variable: db
--
-- Text rules: compare monetary numerically (trailing zeros may differ). customer_id is text and
-- must be compared as text (leading zeros are significant).
--
--   beeline -u jdbc:hive2://HOST:PORT --hivevar db=retailpulse --silent=true \
--           --outputformat=tsv2 -f hql/export/customer_rfm.hql

SELECT
  customer_id AS customer_id,
  CAST(recency_days AS STRING) AS recency_days,
  CAST(frequency AS STRING) AS frequency,
  CAST(monetary AS STRING) AS monetary,
  CAST(r_score AS STRING) AS r_score,
  CAST(f_score AS STRING) AS f_score,
  CAST(m_score AS STRING) AS m_score
FROM ${hivevar:db}.v_customer_rfm
ORDER BY customer_id ASC;
