-- View v_top_products: one row per stock code that has at least one valid sale, all codes kept.
-- Mirrors retailpulse.analytics.reference.top_products (column names and order match
-- PRODUCT_COLUMNS and data/reference/top_products.csv). EXECUTED on Hive 4.1.0.
--
-- Required variable: db
--
-- Policy (identical to the Python reference):
--   * Valid sale = is_valid_sale, nothing else. Revenue = SUM(line_revenue).
--   * stock_code is case-sensitive and used exactly as stored: '85123a' and '85123A' are two
--     different codes and are not merged (Hive STRING grouping is case-sensitive).
--   * Alphabetic-only codes (POST, DOT, M, ...) are INCLUDED in the ranking and only flagged by
--     is_alpha_only_code = the whole code is ASCII letters. 'BANK CHARGES' has a space and is not
--     flagged. The flag is not a product classification.
--   * description = the most frequent non-missing description among the code's valid-sale rows;
--     ties go to the alphabetically smallest string (byte order, uppercase before lowercase).
--     Descriptions are compared exactly as stored. NULL when the code has none.
--   * Deterministic ranking: revenue_rank = ROW_NUMBER() ordered by revenue DESC, stock_code ASC;
--     unit_rank = ROW_NUMBER() ordered by units DESC, stock_code ASC. Ranks are unique positions
--     1..n. Row order never breaks a tie. Many codes tie on units, so unit_rank among tied codes
--     is effectively alphabetical.
--   * A valid-sale row with a NULL or blank stock_code would form a NULL group; the check
--     valid_sale_rows_without_stock_code (hql/checks/reconciliation_04_*.hql) must be 0; it was.
--
-- VERIFIED on Hive 4.1.0: string ordering and RLIKE behaved as described for the characters in
-- this data (ASCII codes; 32 descriptions contain a pound sign), and hql/export/top_products.hql
-- matched data/reference/top_products.csv (3921 rows, same row order) under
-- `retailpulse hive compare`.

CREATE OR REPLACE VIEW ${hivevar:db}.v_top_products AS
WITH valid AS (
  SELECT stock_code, description, invoice_no, quantity, line_revenue
  FROM ${hivevar:db}.retail_transactions
  WHERE is_valid_sale
),
agg AS (
  SELECT
    stock_code,
    CAST(SUM(line_revenue) AS DECIMAL(24,2)) AS gross_revenue,
    SUM(quantity) AS valid_units,
    COUNT(DISTINCT invoice_no) AS valid_invoices
  FROM valid
  GROUP BY stock_code
),
description_counts AS (
  SELECT stock_code, description, COUNT(*) AS n
  FROM valid
  WHERE description IS NOT NULL AND trim(description) <> ''
  GROUP BY stock_code, description
),
description_pick AS (
  SELECT stock_code, description
  FROM (
    SELECT
      stock_code,
      description,
      ROW_NUMBER() OVER (PARTITION BY stock_code ORDER BY n DESC, description ASC) AS pick
    FROM description_counts
  ) ranked
  WHERE pick = 1
)
SELECT
  a.stock_code AS stock_code,
  p.description AS description,
  a.gross_revenue AS gross_revenue,
  a.valid_units AS valid_units,
  a.valid_invoices AS valid_invoices,
  ROW_NUMBER() OVER (ORDER BY a.gross_revenue DESC, a.stock_code ASC) AS revenue_rank,
  ROW_NUMBER() OVER (ORDER BY a.valid_units DESC, a.stock_code ASC) AS unit_rank,
  (a.stock_code RLIKE '^[A-Za-z]+$') AS is_alpha_only_code
FROM agg a
LEFT JOIN description_pick p ON a.stock_code = p.stock_code;
