-- Athena external table over the Parquet lake that `qra sync-s3` mirrors to S3.
-- Before running: replace both YOUR_BUCKET placeholders with your bucket name, and run
-- `CREATE DATABASE IF NOT EXISTS qra;` first (the Athena console runs one statement at a time).
-- Partition projection computes the year partitions from the range and the location template,
-- so a new year is queryable as soon as its files are in S3: no MSCK REPAIR TABLE or ADD PARTITION.

CREATE EXTERNAL TABLE IF NOT EXISTS qra.daily_market_prices (
    trade_date   timestamp,
    ticker       string,
    open         double,
    high         double,
    low          double,
    close        double,
    adj_close    double,
    volume       bigint,
    dividends    double,
    stock_splits double
)
PARTITIONED BY (year int)
STORED AS PARQUET
LOCATION 's3://YOUR_BUCKET/daily_market_prices/'
TBLPROPERTIES (
    'projection.enabled'        = 'true',
    'projection.year.type'      = 'integer',
    'projection.year.range'     = '2010,2100',
    'storage.location.template' = 's3://YOUR_BUCKET/daily_market_prices/year=${year}/'
);
