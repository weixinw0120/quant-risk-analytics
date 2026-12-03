-- One row per (trade_date, ticker). Raw OHLC and adj_close are on different
-- bases (adj_close is dividend/split adjusted), so only raw OHLC is range-checked.
CREATE TABLE IF NOT EXISTS daily_market_prices (
    trade_date    DATE             NOT NULL,
    ticker        TEXT             NOT NULL,
    open          DOUBLE PRECISION NOT NULL,
    high          DOUBLE PRECISION NOT NULL,
    low           DOUBLE PRECISION NOT NULL,
    close         DOUBLE PRECISION NOT NULL,
    adj_close     DOUBLE PRECISION,
    volume        BIGINT           NOT NULL,
    dividends     DOUBLE PRECISION,
    stock_splits  DOUBLE PRECISION,

    CONSTRAINT primary_composite_key PRIMARY KEY (trade_date, ticker),
    CONSTRAINT positive_open      CHECK (open > 0),
    CONSTRAINT positive_close     CHECK (close > 0),
    CONSTRAINT positive_high      CHECK (high > 0),
    CONSTRAINT positive_low       CHECK (low > 0),
    CONSTRAINT nonnegative_volume CHECK (volume >= 0),
    CONSTRAINT valid_low          CHECK (low <= open AND low <= close),
    CONSTRAINT valid_high         CHECK (high >= open AND high >= close)
);

-- One row per security, keyed by an id that never changes (tickers do).
CREATE TABLE IF NOT EXISTS security_master (
    security_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL
);

-- Ticker a security used over [valid_from, valid_to); NULL valid_to = still in use.
CREATE TABLE IF NOT EXISTS ticker_history (
    security_id TEXT NOT NULL REFERENCES security_master(security_id),
    ticker      TEXT NOT NULL,
    valid_from  DATE NOT NULL,
    valid_to    DATE,

    CONSTRAINT ticker_history_pkey   PRIMARY KEY (security_id, valid_from),
    CONSTRAINT valid_ticker_interval CHECK (valid_to IS NULL OR valid_to > valid_from)
);