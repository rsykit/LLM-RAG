-- =====================================================================
-- KPI views (SQLite)
-- load_db.py runs this whole file after loading the CSVs.
-- These views feed both the Tableau CSV exports and the text-to-SQL LLM.
--
-- Recipe for every view:
--   1. Decide the GRAIN: what is one row? (a month, a category, a state...)
--   2. Pre-aggregate any table that has MANY rows per order (payments,
--      items, reviews) in a CTE, so joins don't duplicate rows.
--   3. Join, filter (WHERE), group by the grain, then compute the KPIs.
--   4. Test the SELECT on its own first, then wrap it in CREATE VIEW.
-- =====================================================================


-- ---------------------------------------------------------------------
-- kpi_monthly: one row per month of purchases
-- Columns: month, orders, revenue, aov, on_time_rate
-- ---------------------------------------------------------------------

-- DROP first so that editing this file and rerunning load_db.py replaces
-- the old view. (CREATE VIEW IF NOT EXISTS alone would keep the old one.)
DROP VIEW IF EXISTS kpi_monthly;

CREATE VIEW kpi_monthly AS

-- CTE ("WITH ... AS"): a temporary named result used only in this query.
-- An order can have several payment rows (e.g. voucher + credit card),
-- so we first sum payments per order -> exactly ONE row per order_id.
-- Joining order_payments directly would duplicate orders and inflate
-- COUNT(*) and AVG().
WITH pay AS (
  SELECT order_id,
         SUM(payment_value) AS value       -- total paid for this order
  FROM order_payments
  GROUP BY order_id
)

SELECT
       -- Timestamps are stored as text like '2017-03-15 10:22:01'.
       -- strftime('%Y-%m', ...) cuts that down to '2017-03' = the grain.
       strftime('%Y-%m', o.order_purchase_timestamp)            AS month,

       -- Thanks to the CTE, each row is one order, so COUNT(*) = orders.
       COUNT(*)                                                 AS orders,

       -- Total revenue in the month, rounded to cents.
       ROUND(SUM(pay.value), 2)                                 AS revenue,

       -- AOV (average order value) = revenue / orders.
       ROUND(AVG(pay.value), 2)                                 AS aov,

       -- Rate trick: a comparison returns 1 (true) or 0 (false) in SQLite,
       -- so AVG(condition) = share of rows where it's true.
       -- The dates compare correctly as text because they're in
       -- 'YYYY-MM-DD HH:MM:SS' format. date() drops the time, so a parcel
       -- delivered at 3pm on its estimated day counts as on time (the
       -- estimate has no time). Rows with a missing date give NULL, and
       -- AVG ignores NULLs.
       ROUND(AVG(date(o.order_delivered_customer_date)
                 <= date(o.order_estimated_delivery_date)), 3)  AS on_time_rate

-- "o" is an alias, so we can write o.column instead of orders.column.
-- USING (order_id) = ON o.order_id = pay.order_id, when both sides
-- have a column with the same name.
FROM orders o
JOIN pay USING (order_id)

-- Only completed orders: cancelled/unavailable orders aren't revenue,
-- and undelivered orders have no delivery date for on_time_rate.
WHERE o.order_status = 'delivered'

-- One output row per month. SQLite lets you use the alias "month" here.
GROUP BY month;


-- ---------------------------------------------------------------------
-- order_facts: one row per order, with everything the other views need
--
-- This is a TABLE, not a view: it's reused by several views and by the
-- text-to-SQL LLM, so computing it once makes all of those faster.
-- An order's category/seller = those of its most expensive item.
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS order_facts;

CREATE TABLE order_facts AS
WITH pay AS (
  SELECT order_id, SUM(payment_value) AS revenue
  FROM order_payments GROUP BY order_id
),
rev AS (
  SELECT order_id, AVG(review_score) AS review_score
  FROM order_reviews GROUP BY order_id
),
-- Window functions: rank each order's items by price without collapsing rows
main_item AS (
  SELECT order_id, product_id, seller_id,
         COUNT(*)     OVER (PARTITION BY order_id)                                AS n_items,
         ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY price DESC, order_item_id) AS rn
  FROM order_items
)
SELECT o.order_id,
       o.order_status,
       o.order_purchase_timestamp                                   AS purchased_at,
       strftime('%Y-%m', o.order_purchase_timestamp)                AS month,
       c.customer_state,
       COALESCE(t.product_category_name_english,
                p.product_category_name, 'unknown')                 AS category,
       mi.seller_id,
       s.seller_state,
       mi.n_items,
       ROUND(pay.revenue, 2)                                        AS revenue,
       -- julianday() turns a date into a number of days, so subtracting
       -- two of them gives the gap in days
       ROUND(julianday(o.order_delivered_customer_date)
             - julianday(o.order_purchase_timestamp), 1)            AS delivery_days,
       julianday(date(o.order_delivered_customer_date))
             - julianday(date(o.order_estimated_delivery_date))     AS days_late,
       CASE WHEN o.order_delivered_customer_date IS NULL THEN NULL
            WHEN date(o.order_delivered_customer_date)
                 > date(o.order_estimated_delivery_date) THEN 1
            ELSE 0 END                                              AS is_late,
       rev.review_score
FROM orders o
LEFT JOIN customers c                         ON c.customer_id = o.customer_id
LEFT JOIN main_item mi                        ON mi.order_id = o.order_id AND mi.rn = 1
LEFT JOIN products p                          ON p.product_id = mi.product_id
LEFT JOIN product_category_name_translation t ON t.product_category_name = p.product_category_name
LEFT JOIN sellers s                           ON s.seller_id = mi.seller_id
LEFT JOIN pay                                 ON pay.order_id = o.order_id
LEFT JOIN rev                                 ON rev.order_id = o.order_id;


-- ---------------------------------------------------------------------
-- kpi_category: one row per product category
-- Columns: category, orders, items_sold, revenue, avg_item_price,
--          avg_review_score, low_review_rate, late_rate
--
-- Sales are counted per ITEM (an order can contain several categories);
-- review score and lateness are per ORDER, using order_facts.
-- ---------------------------------------------------------------------
DROP VIEW IF EXISTS kpi_category;

CREATE VIEW kpi_category AS
WITH items AS (
  SELECT i.order_id,
         i.price,
         COALESCE(t.product_category_name_english,
                  p.product_category_name, 'unknown') AS category
  FROM order_items i
  JOIN orders o                                 ON o.order_id = i.order_id
  LEFT JOIN products p                          ON p.product_id = i.product_id
  LEFT JOIN product_category_name_translation t ON t.product_category_name = p.product_category_name
  WHERE o.order_status = 'delivered'
),
sales AS (
  SELECT category,
         COUNT(DISTINCT order_id) AS orders,    -- DISTINCT: one order, many items
         COUNT(*)                 AS items_sold,
         ROUND(SUM(price), 2)     AS revenue,
         ROUND(AVG(price), 2)     AS avg_item_price
  FROM items GROUP BY category
),
quality AS (
  SELECT category,
         ROUND(AVG(review_score), 2)      AS avg_review_score,
         ROUND(AVG(review_score <= 2), 3) AS low_review_rate,   -- share of 1-2 star
         ROUND(AVG(is_late), 3)           AS late_rate
  FROM order_facts
  WHERE order_status = 'delivered'
  GROUP BY category
)
SELECT s.*, q.avg_review_score, q.low_review_rate, q.late_rate
FROM sales s
LEFT JOIN quality q USING (category);


-- ---------------------------------------------------------------------
-- kpi_state: one row per customer state (2-letter code, e.g. SP, RJ)
-- Columns: customer_state, orders, revenue, avg_delivery_days,
--          late_rate, avg_review_score
-- ---------------------------------------------------------------------
DROP VIEW IF EXISTS kpi_state;

CREATE VIEW kpi_state AS
SELECT customer_state,
       COUNT(*)                     AS orders,
       ROUND(SUM(revenue), 2)       AS revenue,
       ROUND(AVG(delivery_days), 1) AS avg_delivery_days,
       ROUND(AVG(is_late), 3)       AS late_rate,
       ROUND(AVG(review_score), 2)  AS avg_review_score
FROM order_facts
WHERE order_status = 'delivered'
GROUP BY customer_state;


-- ---------------------------------------------------------------------
-- kpi_delivery_vs_review: does lateness hurt review scores?
-- One row per delivery bucket. sort_order keeps buckets in a sensible
-- order in Tableau.
-- ---------------------------------------------------------------------
DROP VIEW IF EXISTS kpi_delivery_vs_review;

CREATE VIEW kpi_delivery_vs_review AS
SELECT CASE WHEN days_late <= 0  THEN 1
            WHEN days_late <= 3  THEN 2
            WHEN days_late <= 7  THEN 3
            WHEN days_late <= 14 THEN 4
            ELSE 5 END                       AS sort_order,
       CASE WHEN days_late <= 0  THEN 'On time or early'
            WHEN days_late <= 3  THEN '1-3 days late'
            WHEN days_late <= 7  THEN '4-7 days late'
            WHEN days_late <= 14 THEN '8-14 days late'
            ELSE '15+ days late' END         AS delivery_status,
       COUNT(*)                              AS orders,
       ROUND(AVG(review_score), 2)           AS avg_review_score,
       ROUND(AVG(review_score <= 2), 3)      AS low_review_rate
FROM order_facts
WHERE order_status = 'delivered'
  AND days_late IS NOT NULL
  AND review_score IS NOT NULL
GROUP BY sort_order, delivery_status;


-- ---------------------------------------------------------------------
-- kpi_seller: one row per seller with at least 30 delivered orders
-- (HAVING filters AFTER grouping; WHERE filters before)
-- ---------------------------------------------------------------------
DROP VIEW IF EXISTS kpi_seller;

CREATE VIEW kpi_seller AS
WITH order_seller AS (
  -- one row per (order, seller), so multi-item orders count once
  SELECT order_id, seller_id, SUM(price) AS revenue
  FROM order_items GROUP BY order_id, seller_id
)
SELECT os.seller_id,
       s.seller_state,
       COUNT(*)                      AS orders,
       ROUND(SUM(os.revenue), 2)     AS revenue,
       ROUND(AVG(f.review_score), 2) AS avg_review_score,
       ROUND(AVG(f.is_late), 3)      AS late_rate
FROM order_seller os
JOIN order_facts f   ON f.order_id = os.order_id
LEFT JOIN sellers s  ON s.seller_id = os.seller_id
WHERE f.order_status = 'delivered'
GROUP BY os.seller_id, s.seller_state
HAVING COUNT(*) >= 30;


-- ---------------------------------------------------------------------
-- review_docs: one row per review WITH a written comment.
-- This is the source text for the RAG index (src/build_index.py);
-- the extra columns become metadata used to filter searches.
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS review_docs;

CREATE TABLE review_docs AS
SELECT r.review_id,
       r.order_id,
       r.review_score,
       r.review_comment_title           AS title,
       r.review_comment_message         AS message,
       date(r.review_creation_date)     AS review_date,
       f.category,
       f.customer_state,
       f.is_late,
       f.days_late
FROM order_reviews r
LEFT JOIN order_facts f ON f.order_id = r.order_id
WHERE TRIM(COALESCE(r.review_comment_message, '')) <> '';
