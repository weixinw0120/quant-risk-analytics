-- Freshness per ticker: calendar days from the latest trade_date to today.
-- A ticker is stale after more than 4 days, because a weekend plus a one-day holiday is at most 4.
-- Limitations: a longer market closure raises a false alarm (e.g. Hurricane Sandy: no trading
-- between 2012-10-26 and 2012-10-31), and a feed that stops for up to 4 days goes unnoticed.
-- Comparing against the last trading day from an exchange calendar would fix both.
-- Runs unchanged on Athena and on DuckDB.

SELECT
    ticker,
    CAST(max(trade_date) AS date)                                     AS last_date,
    date_diff('day', CAST(max(trade_date) AS date), current_date)     AS days_stale,
    date_diff('day', CAST(max(trade_date) AS date), current_date) > 4 AS is_stale
FROM qra.daily_market_prices
GROUP BY ticker
ORDER BY ticker;
