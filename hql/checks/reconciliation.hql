-- Reconciliation checks as ONE query: one row per check, (check_name, actual).
-- SUPERSEDED. On Hive 4.1.0 this query FAILED twice (the second time with tez.counters.max=200
-- requested for the session) with "Counters limit exceeded: Too many counters: 121 max=120".
-- It stays as the reference definition of the 27 checks. Run the 8 batch files
-- reconciliation_01_*.hql ... reconciliation_08_*.hql instead (see docs/hive.md): run that way,
-- all 27 checks passed. This combined query itself has never passed.
--
-- Required variable: db
--
-- No expected value appears in this file. Expected values are produced by
-- retailpulse.hive_contract.expected_values() from the verified reference manifest, the quality
-- report and an independent pass over the cleaned CSV, and are compared with these results by
-- retailpulse.hive_contract.compare(). The check names here must equal the names in
-- hive_contract.CHECKS (an offline test enforces this).
--
-- Checks whose expected value is always 0 are structural: they detect rows that failed to parse
-- (NULL after typing), booleans that were neither 'True' nor 'False', and valid sales without a
-- stock code.
--
--   beeline -u jdbc:hive2://HOST:PORT --hivevar db=retailpulse --silent=true \
--           --outputformat=tsv2 -f hql/checks/reconciliation.hql

SELECT check_name, actual
FROM (
  SELECT 'raw_rows' AS check_name, CAST(COUNT(*) AS STRING) AS actual
  FROM ${hivevar:db}.retail_raw_csv
  UNION ALL
  SELECT 'transaction_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions
  UNION ALL
  SELECT 'valid_sale_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE is_valid_sale
  UNION ALL
  SELECT 'valid_sale_revenue', CAST(SUM(line_revenue) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE is_valid_sale
  UNION ALL
  SELECT 'valid_units', CAST(SUM(quantity) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE is_valid_sale
  UNION ALL
  SELECT 'cancellation_rows', CAST(COUNT(*) AS STRING)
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
  UNION ALL
  SELECT 'missing_customer_rows', CAST(COUNT(*) AS STRING)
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
  UNION ALL
  SELECT 'valid_sale_rows_without_stock_code', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.retail_transactions
  WHERE is_valid_sale AND (stock_code IS NULL OR trim(stock_code) = '')
  UNION ALL
  SELECT 'monthly_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.v_monthly_revenue
  UNION ALL
  SELECT 'country_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.v_country_sales
  UNION ALL
  SELECT 'product_rows', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.v_top_products
  UNION ALL
  SELECT 'rfm_customers', CAST(COUNT(*) AS STRING)
  FROM ${hivevar:db}.v_customer_rfm
  UNION ALL
  SELECT 'monthly_gross_total', CAST(SUM(gross_revenue) AS STRING)
  FROM ${hivevar:db}.v_monthly_revenue
  UNION ALL
  SELECT 'country_gross_total', CAST(SUM(gross_revenue) AS STRING)
  FROM ${hivevar:db}.v_country_sales
  UNION ALL
  SELECT 'product_gross_total', CAST(SUM(gross_revenue) AS STRING)
  FROM ${hivevar:db}.v_top_products
  UNION ALL
  SELECT 'product_units_total', CAST(SUM(valid_units) AS STRING)
  FROM ${hivevar:db}.v_top_products
  UNION ALL
  SELECT 'rfm_snapshot',
         date_format(date_add(date_format(MAX(invoice_ts), 'yyyy-MM-dd'), 1), 'yyyy-MM-dd')
  FROM ${hivevar:db}.retail_transactions WHERE is_valid_sale
  UNION ALL
  SELECT 'rfm_monetary_total', CAST(SUM(monetary) AS STRING)
  FROM ${hivevar:db}.v_customer_rfm
  UNION ALL
  SELECT 'unattributed_revenue', CAST(SUM(line_revenue) AS STRING)
  FROM ${hivevar:db}.retail_transactions WHERE is_valid_sale AND customer_id IS NULL
) checks
ORDER BY check_name;
