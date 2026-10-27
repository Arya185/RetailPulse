-- Export query for v_monthly_revenue. EXECUTED on Hive 4.1.0: its output passed
-- `retailpulse hive compare` against data/reference/monthly_revenue.csv (13 rows, tsv layout).
-- Output columns and order equal data/reference/monthly_revenue.csv (MONTHLY_COLUMNS), and the
-- rows are ordered by month as in the Python reference.
--
-- Required variable: db
--
-- Text rules (the comparison must be numeric, not byte for byte):
--   * Decimals are cast to STRING; Hive may print a different number of trailing zeros than the
--     Python export ('12.5' vs '12.50'). Compare as Decimal values.
--   * A NULL avg_order_value is written as an empty field, like the Python export.
--   * Booleans: Hive 4.1.0 prints CAST(boolean AS STRING) as TRUE / FALSE (observed), so the
--     value is lower-cased to true / false.
--
-- Intended use (after the cluster is ready; descriptions contain commas, so use a tab format):
--   beeline -u jdbc:hive2://HOST:PORT --hivevar db=retailpulse --silent=true \
--           --outputformat=tsv2 -f hql/export/monthly_revenue.hql

SELECT
  month AS month,
  CAST(gross_revenue AS STRING) AS gross_revenue,
  CAST(valid_invoices AS STRING) AS valid_invoices,
  CAST(valid_units AS STRING) AS valid_units,
  CAST(known_customers AS STRING) AS known_customers,
  COALESCE(CAST(avg_order_value AS STRING), '') AS avg_order_value,
  CAST(cancellation_revenue AS STRING) AS cancellation_revenue,
  CAST(cancellation_invoices AS STRING) AS cancellation_invoices,
  CAST(gross_plus_cancellations AS STRING) AS gross_plus_cancellations,
  CAST(negative_quantity_noncancel_rows AS STRING) AS negative_quantity_noncancel_rows,
  CAST(nonpositive_price_rows AS STRING) AS nonpositive_price_rows,
  LOWER(CAST(is_partial_month AS STRING)) AS is_partial_month
FROM ${hivevar:db}.v_monthly_revenue
ORDER BY month ASC;
