-- Export query for v_top_products (ALL stock codes, no LIMIT). EXECUTED on Hive 4.1.0: its output
-- passed `retailpulse hive compare` against data/reference/top_products.csv (3921 rows, tsv).
-- Output columns and order equal data/reference/top_products.csv (PRODUCT_COLUMNS). Rows are
-- ordered by revenue_rank, as in the Python reference. ORDER BY uses the view column
-- (v.revenue_rank, an INT): a bare "revenue_rank" would resolve to the STRING alias and sort
-- as 1, 10, 100, ...
-- Booleans: Hive 4.1.0 prints CAST(boolean AS STRING) as TRUE / FALSE, so it is lower-cased.
--
-- Required variable: db
--
-- Text rules: compare decimals numerically. A NULL description is written as an empty field.
-- Descriptions may contain commas and double quotes, so export with a tab-separated format
-- (the data contains no tab characters).
--
--   beeline -u jdbc:hive2://HOST:PORT --hivevar db=retailpulse --silent=true \
--           --outputformat=tsv2 -f hql/export/top_products.hql

SELECT
  stock_code AS stock_code,
  COALESCE(description, '') AS description,
  CAST(gross_revenue AS STRING) AS gross_revenue,
  CAST(valid_units AS STRING) AS valid_units,
  CAST(valid_invoices AS STRING) AS valid_invoices,
  CAST(revenue_rank AS STRING) AS revenue_rank,
  CAST(unit_rank AS STRING) AS unit_rank,
  LOWER(CAST(is_alpha_only_code AS STRING)) AS is_alpha_only_code
FROM ${hivevar:db}.v_top_products v
ORDER BY v.revenue_rank ASC;
