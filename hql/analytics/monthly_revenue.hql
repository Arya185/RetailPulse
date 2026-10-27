-- View v_monthly_revenue: one row per calendar month present in retail_transactions.
-- Mirrors retailpulse.analytics.reference.monthly_revenue (column names and order match
-- MONTHLY_COLUMNS and data/reference/monthly_revenue.csv). EXECUTED on Hive 4.1.0.
--
-- Required variable: db
--
-- Policy (identical to the Python reference):
--   * gross_revenue = SUM(line_revenue) over rows with is_valid_sale, and only those. The flag is
--     read, never redefined here.
--   * valid_invoices = distinct invoice_no among valid-sale rows. valid_units = SUM(quantity).
--   * known_customers = distinct non-NULL customer_id among valid-sale rows. Valid sales with an
--     unknown customer stay in revenue, invoices and units; they are only left out of this count.
--   * cancellation_revenue / cancellation_invoices: rows with is_cancellation (revenue is
--     normally negative), counted in the month of the cancellation row itself.
--   * gross_plus_cancellations = gross + cancellation revenue. Plain addition, NOT exact net
--     revenue: cancellations are not linked to the invoice they reverse.
--   * negative_quantity_noncancel_rows: is_negative_quantity AND NOT is_cancellation.
--     nonpositive_price_rows: is_nonpositive_price over all row types. The two overlap in some rows
--     and are not additive. Adjustments are neither valid sales nor cancellations, so they appear
--     in no revenue column.
--   * avg_order_value = gross_revenue / valid_invoices, rounded HALF UP to cents once. It is
--     computed with integer cents, (2*cents + n) DIV (2*n), so no decimal-division rounding rule
--     can change the result. NULL when the month has no valid invoice.
--   * is_partial_month (derived from the data, no month is hard-coded): the first month is partial
--     if the earliest invoice date is after that month's first day; the last month is partial if
--     the latest invoice date is before that month's last day. Coverage uses ALL rows, as the
--     Python reference does. For the UCI data this marks only the final month, 2011-12.
--
-- VERIFIED on Hive 4.1.0: the DIV operator, last_day(string) and date_format on 'yyyy-MM-dd'
-- strings ran, and hql/export/monthly_revenue.hql matched data/reference/monthly_revenue.csv
-- (13 rows, exact decimals) under `retailpulse hive compare`.

CREATE OR REPLACE VIEW ${hivevar:db}.v_monthly_revenue AS
WITH coverage AS (
  SELECT
    date_format(MIN(invoice_ts), 'yyyy-MM-dd') AS first_day_seen,
    date_format(MAX(invoice_ts), 'yyyy-MM-dd') AS last_day_seen
  FROM ${hivevar:db}.retail_transactions
),
by_month AS (
  SELECT
    date_format(invoice_ts, 'yyyy-MM') AS month,
    CAST(COALESCE(SUM(CASE WHEN is_valid_sale THEN line_revenue END), 0) AS DECIMAL(24,2)) AS gross_revenue,
    COUNT(DISTINCT CASE WHEN is_valid_sale THEN invoice_no END) AS valid_invoices,
    COALESCE(SUM(CASE WHEN is_valid_sale THEN quantity END), 0) AS valid_units,
    COUNT(DISTINCT CASE WHEN is_valid_sale THEN customer_id END) AS known_customers,
    CAST(COALESCE(SUM(CASE WHEN is_cancellation THEN line_revenue END), 0) AS DECIMAL(24,2)) AS cancellation_revenue,
    COUNT(DISTINCT CASE WHEN is_cancellation THEN invoice_no END) AS cancellation_invoices,
    SUM(CASE WHEN is_negative_quantity AND NOT is_cancellation THEN 1 ELSE 0 END) AS negative_quantity_noncancel_rows,
    SUM(CASE WHEN is_nonpositive_price THEN 1 ELSE 0 END) AS nonpositive_price_rows
  FROM ${hivevar:db}.retail_transactions
  GROUP BY date_format(invoice_ts, 'yyyy-MM')
)
SELECT
  m.month AS month,
  m.gross_revenue AS gross_revenue,
  m.valid_invoices AS valid_invoices,
  m.valid_units AS valid_units,
  m.known_customers AS known_customers,
  CASE WHEN m.valid_invoices = 0 THEN NULL
       ELSE CAST(
              CAST(((2 * CAST(m.gross_revenue * 100 AS BIGINT)) + m.valid_invoices)
                   DIV (2 * m.valid_invoices) AS DECIMAL(24,2)) / 100
            AS DECIMAL(24,2))
  END AS avg_order_value,
  m.cancellation_revenue AS cancellation_revenue,
  m.cancellation_invoices AS cancellation_invoices,
  CAST(m.gross_revenue + m.cancellation_revenue AS DECIMAL(24,2)) AS gross_plus_cancellations,
  m.negative_quantity_noncancel_rows AS negative_quantity_noncancel_rows,
  m.nonpositive_price_rows AS nonpositive_price_rows,
  (
    (m.month = date_format(c.first_day_seen, 'yyyy-MM')
       AND c.first_day_seen > concat(date_format(c.first_day_seen, 'yyyy-MM'), '-01'))
    OR
    (m.month = date_format(c.last_day_seen, 'yyyy-MM')
       AND c.last_day_seen < last_day(c.last_day_seen))
  ) AS is_partial_month
FROM by_month m
CROSS JOIN coverage c;
