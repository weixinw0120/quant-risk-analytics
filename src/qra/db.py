"""PostgreSQL access. Connection settings come from standard libpq environment
variables, so no credentials live in the code:

    PGHOST (default localhost), PGPORT (5432), PGDATABASE (quant_lab),
    PGUSER (postgres), PGPASSWORD (or a pgpass file).
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from datetime import date
from importlib.resources import files

import pandas as pd
import psycopg

QUOTE_COLUMNS = [
    "trade_date", "ticker", "open", "high", "low", "close",
    "adj_close", "volume", "dividends", "stock_splits",
]

UPSERT_SQL = f"""
INSERT INTO daily_market_prices ({", ".join(QUOTE_COLUMNS)})
VALUES ({", ".join(["%s"] * len(QUOTE_COLUMNS))})
ON CONFLICT (trade_date, ticker) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in QUOTE_COLUMNS[2:])}
"""


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.getenv("PGHOST", "localhost"),
        port=os.getenv("PGPORT", "5432"),
        dbname=os.getenv("PGDATABASE", "quant_lab"),
        user=os.getenv("PGUSER", "postgres"),
    )


def init_schema(conn: psycopg.Connection) -> None:
    conn.execute(files("qra").joinpath("schema.sql").read_text(encoding="utf-8"))


def upsert_quotes(conn: psycopg.Connection, rows: Iterable[Sequence]) -> int:
    """Insert or overwrite rows keyed by (trade_date, ticker). Re-running with
    the same rows leaves the table unchanged (idempotent)."""
    rows = list(rows)
    with conn.cursor() as cur:
        cur.executemany(UPSERT_SQL, rows)
    return len(rows)


def load_quotes(conn: psycopg.Connection, tickers: Sequence[str], start: str, end: str) -> pd.DataFrame:
    """Long-format quotes for tickers with start <= trade_date <= end."""
    cur = conn.execute(
        f"""
        SELECT {", ".join(QUOTE_COLUMNS)}
        FROM daily_market_prices
        WHERE ticker = ANY(%s) AND trade_date BETWEEN %s AND %s
        ORDER BY trade_date, ticker
        """,
        (list(tickers), start, end),
    )
    quotes = pd.DataFrame(cur.fetchall(), columns=QUOTE_COLUMNS)
    quotes["trade_date"] = pd.to_datetime(quotes["trade_date"])
    return quotes


def upsert_security(conn: psycopg.Connection, security_id: str, name: str) -> None:
    """Insert a security, or update its name if the id already exists."""
    upsert_security_sql = """
    INSERT INTO security_master (security_id, name)
    VALUES (%s, %s)
    ON CONFLICT (security_id) DO UPDATE SET name = EXCLUDED.name
    """
    with conn.cursor() as cur:
        cur.execute(upsert_security_sql, (security_id, name))


def add_ticker(
    conn: psycopg.Connection,
    security_id: str,
    ticker: str,
    valid_from: date,
    valid_to: date | None = None,
) -> None:
    """Record that security_id traded as ticker over [valid_from, valid_to)."""
    add_ticker_sql = """
    INSERT INTO ticker_history (security_id, ticker, valid_from, valid_to)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT (security_id, valid_from) DO UPDATE SET
        ticker = EXCLUDED.ticker,
        valid_to = EXCLUDED.valid_to
    """
    with conn.cursor() as cur:
        cur.execute(add_ticker_sql, (security_id, ticker, valid_from, valid_to))


def ticker_on(conn: psycopg.Connection, security_id: str, on: date) -> str | None:
    """Ticker that security_id used on date `on`, or None if it had none."""
    ticker_on_sql = """
    SELECT ticker
    FROM ticker_history
    WHERE security_id = %s AND valid_from <= %s AND (valid_to IS NULL OR valid_to > %s)
    """
    with conn.cursor() as cur:
        row = cur.execute(ticker_on_sql, (security_id, on, on)).fetchone()
        return row[0] if row else None


def security_id_for(conn: psycopg.Connection, ticker: str, on: date) -> str | None:
    """Which security traded as `ticker` on date `on`, or None."""
    security_id_sql = """
    SELECT security_id
    FROM ticker_history
    WHERE ticker = %s AND valid_from <= %s AND (valid_to IS NULL OR valid_to > %s)
    """
    with conn.cursor() as cur:
        row = cur.execute(security_id_sql, (ticker, on, on)).fetchone()
        return row[0] if row else None


def price_panel(quotes: pd.DataFrame, field: str = "adj_close") -> pd.DataFrame:
    """Wide dates x tickers panel. pivot() raises on duplicate keys, so run the
    quality checks first to get a readable error."""
    return (
        quotes.pivot(index="trade_date", columns="ticker", values=field)
        .sort_index()
        .astype(float)
    )


def load_all_quotes(conn: psycopg.Connection) -> pd.DataFrame:
    """Every row of daily_market_prices in long format (used for the full Parquet snapshot)."""
    cur = conn.execute(
        f"""
        SELECT {", ".join(QUOTE_COLUMNS)}
        FROM daily_market_prices
        ORDER BY trade_date, ticker
        """
    )
    quotes = pd.DataFrame(cur.fetchall(), columns=QUOTE_COLUMNS)
    quotes["trade_date"] = pd.to_datetime(quotes["trade_date"])
    return quotes
