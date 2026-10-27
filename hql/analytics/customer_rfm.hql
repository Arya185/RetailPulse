-- View v_customer_rfm: recency, frequency, monetary and 1..5 scores per known customer.
-- Mirrors retailpulse.analytics.reference.customer_rfm (column names and order match
-- RFM_COLUMNS and data/reference/customer_rfm.csv). EXECUTED on Hive 4.1.0.
--
-- Required variable: db
--
-- Policy (identical to the Python reference):
--   * Population: customers with a non-NULL customer_id and at least one valid sale
--     (is_valid_sale, the only source of purchases). Rows with an unknown customer are NEVER
--     assigned to anyone; their revenue is reported by the check unattributed_revenue. Customers
--     whose rows are all cancellations or invalid rows are not included.
--   * Snapshot date = date of the latest valid-sale timestamp over ALL valid sales (including
--     unknown customers) plus one calendar day. Never the current date or time.
--   * recency_days = calendar days from the date of the customer's latest valid sale to the
--     snapshot date (minimum 1). frequency = distinct valid invoice numbers.
--     monetary = SUM(line_revenue) over the customer's valid sales; cancellations are not netted.
--   * Scores 1..5, 5 = best: recent (small recency), frequent, high-spending.
--       score = 1 + floor(5 * strictly_worse / n)
--     where strictly_worse = RANK() - 1 with the customers ordered worst first, and n is the
--     number of customers. RANK() gives tied customers the same (minimum) rank, so equal values
--     always get equal scores whatever their id. Integer arithmetic only. NTILE is deliberately
--     NOT used: it would split tied customers by arbitrary order.
--       r_score: RANK() over recency_days DESC (largest recency = worst)
--       f_score: RANK() over frequency ASC     m_score: RANK() over monetary ASC
--   * No customer segments are defined here.
--
-- VERIFIED on Hive 4.1.0: the DIV operator, date_add/datediff on 'yyyy-MM-dd' strings and RANK()
-- ran (the scores come back as BIGINT, compared as integers), and hql/export/customer_rfm.hql
-- matched data/reference/customer_rfm.csv (4338 rows) under `retailpulse hive compare`.

CREATE OR REPLACE VIEW ${hivevar:db}.v_customer_rfm AS
WITH snapshot AS (
  SELECT date_format(date_add(date_format(MAX(invoice_ts), 'yyyy-MM-dd'), 1), 'yyyy-MM-dd') AS snapshot_day
  FROM ${hivevar:db}.retail_transactions
  WHERE is_valid_sale
),
customers AS (
  SELECT
    customer_id,
    MAX(date_format(invoice_ts, 'yyyy-MM-dd')) AS last_sale_day,
    COUNT(DISTINCT invoice_no) AS frequency,
    CAST(SUM(line_revenue) AS DECIMAL(24,2)) AS monetary
  FROM ${hivevar:db}.retail_transactions
  WHERE is_valid_sale AND customer_id IS NOT NULL
  GROUP BY customer_id
),
base AS (
  SELECT
    c.customer_id,
    datediff(s.snapshot_day, c.last_sale_day) AS recency_days,
    c.frequency,
    c.monetary
  FROM customers c
  CROSS JOIN snapshot s
),
ranked AS (
  SELECT
    customer_id,
    recency_days,
    frequency,
    monetary,
    RANK() OVER (ORDER BY recency_days DESC) AS r_rank,
    RANK() OVER (ORDER BY frequency ASC) AS f_rank,
    RANK() OVER (ORDER BY monetary ASC) AS m_rank,
    COUNT(*) OVER () AS n
  FROM base
)
SELECT
  customer_id AS customer_id,
  recency_days AS recency_days,
  frequency AS frequency,
  monetary AS monetary,
  1 + (((r_rank - 1) * 5) DIV n) AS r_score,
  1 + (((f_rank - 1) * 5) DIV n) AS f_score,
  1 + (((m_rank - 1) * 5) DIV n) AS m_score
FROM ranked;
