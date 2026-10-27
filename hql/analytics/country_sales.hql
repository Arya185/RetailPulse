-- View v_country_sales: one row per country present in retail_transactions.
-- Mirrors retailpulse.analytics.reference.country_sales (column names and order match
-- COUNTRY_COLUMNS and data/reference/country_sales.csv). EXECUTED on Hive 4.1.0.
--
-- Required variable: db
--
-- Policy (identical to the Python reference):
--   * Valid sale = is_valid_sale, nothing else. Revenue = SUM(line_revenue), never
--     quantity * unit_price.
--   * Country values are used exactly as stored and are never renamed, trimmed or case-folded:
--     'Unspecified' and 'European Community' are ordinary countries. A NULL or blank country is
--     reported as '(missing)' instead of being dropped, so totals always reconcile.
--   * A country with no valid sale still appears, with zero revenue and a zero share.
--   * known_customers = distinct non-NULL customer_id among valid sales; sales with an unknown
--     customer stay in revenue, invoices and units.
--   * valid_invoices counts an invoice number once per country it appears in.
--   * revenue_share_pct = 100 * country revenue / total valid-sale revenue, rounded HALF UP to
--     4 decimals once. Computed in integer arithmetic (units of 0.0001 percent) so no decimal
--     division rounding rule can change the result. NULL for every row when total revenue is 0.
--     Rounded shares may not add up to exactly 100.
--   * Result order for exports (see hql/export): revenue DESC, then country ASC (plain
--     byte order, which equals Python's order for the ASCII country names in this data).
--
-- VERIFIED on Hive 4.1.0: the DIV operator ran, and hql/export/country_sales.hql matched
-- data/reference/country_sales.csv (38 rows, exact decimals, same row order) under
-- `retailpulse hive compare`. Compare decimals numerically, not byte for byte.

CREATE OR REPLACE VIEW ${hivevar:db}.v_country_sales AS
WITH normalized AS (
  SELECT
    CASE WHEN country IS NULL OR trim(country) = '' THEN '(missing)' ELSE country END AS country,
    invoice_no,
    quantity,
    customer_id,
    line_revenue,
    is_valid_sale
  FROM ${hivevar:db}.retail_transactions
),
by_country AS (
  SELECT
    country,
    CAST(COALESCE(SUM(CASE WHEN is_valid_sale THEN line_revenue END), 0) AS DECIMAL(24,2)) AS gross_revenue,
    COUNT(DISTINCT CASE WHEN is_valid_sale THEN invoice_no END) AS valid_invoices,
    COALESCE(SUM(CASE WHEN is_valid_sale THEN quantity END), 0) AS valid_units,
    COUNT(DISTINCT CASE WHEN is_valid_sale THEN customer_id END) AS known_customers
  FROM normalized
  GROUP BY country
),
totals AS (
  SELECT CAST(COALESCE(SUM(gross_revenue), 0) * 100 AS BIGINT) AS total_cents
  FROM by_country
)
SELECT
  b.country AS country,
  b.gross_revenue AS gross_revenue,
  b.valid_invoices AS valid_invoices,
  b.valid_units AS valid_units,
  b.known_customers AS known_customers,
  CASE WHEN t.total_cents = 0 THEN NULL
       ELSE CAST(
              CAST(((2 * 1000000 * CAST(b.gross_revenue * 100 AS BIGINT)) + t.total_cents)
                   DIV (2 * t.total_cents) AS DECIMAL(24,4)) / 10000
            AS DECIMAL(10,4))
  END AS revenue_share_pct
FROM by_country b
CROSS JOIN totals t;
