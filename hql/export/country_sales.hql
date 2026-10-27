-- Export query for v_country_sales. EXECUTED on Hive 4.1.0: its output passed
-- `retailpulse hive compare` against data/reference/country_sales.csv (38 rows, tsv layout).
-- Output columns and order equal data/reference/country_sales.csv (COUNTRY_COLUMNS). Rows are
-- ordered by revenue DESC then country ASC, as in the Python reference. ORDER BY uses the view
-- columns (v.gross_revenue, a DECIMAL): a bare "gross_revenue" would resolve to the STRING alias
-- in the select list and sort as text.
--
-- Required variable: db
--
-- Text rules: compare decimals numerically (trailing zeros may differ). A NULL
-- revenue_share_pct (total revenue 0) is written as an empty field.
--
--   beeline -u jdbc:hive2://HOST:PORT --hivevar db=retailpulse --silent=true \
--           --outputformat=tsv2 -f hql/export/country_sales.hql

SELECT
  country AS country,
  CAST(gross_revenue AS STRING) AS gross_revenue,
  CAST(valid_invoices AS STRING) AS valid_invoices,
  CAST(valid_units AS STRING) AS valid_units,
  CAST(known_customers AS STRING) AS known_customers,
  COALESCE(CAST(revenue_share_pct AS STRING), '') AS revenue_share_pct
FROM ${hivevar:db}.v_country_sales v
ORDER BY v.gross_revenue DESC, v.country ASC;
