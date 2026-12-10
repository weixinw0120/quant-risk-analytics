-- Coverage per ticker and year: rows, distinct trading days, duplicate rows, first and last date.
-- n_duplicates > 0 means the same (ticker, trade_date) appears more than once, for example when an
-- old and a new Parquet file sit in the same partition. Runs unchanged on Athena and on DuckDB.

SELECT
    ticker,
    year,
    count(*)                                            AS n_rows,
    count(DISTINCT CAST(trade_date AS date))            AS n_days,
    count(*) - count(DISTINCT CAST(trade_date AS date)) AS n_duplicates,
    CAST(min(trade_date) AS date)                       AS first_date,
    CAST(max(trade_date) AS date)                       AS last_date
FROM qra.daily_market_prices
GROUP BY ticker, year
ORDER BY ticker, year;
