"""The Athena queries in sql/athena/, run unchanged on DuckDB against a small lake in tmp_path.

DuckDB gets a view with the same name as the Athena table (qra.daily_market_prices), so the SQL
text is executed exactly as committed. The DDL itself only runs on Athena; it is checked here
for the bucket placeholder only.
"""

import re
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from qra.lake import export_parquet

TODAY = date.today()
TEN_DAYS_AGO = TODAY - timedelta(days=10)

# SPY has the same trade_date twice in 2025. QQQ's last day is today and SPY's is ten days ago,
# so freshness sees one fresh and one stale ticker whatever day the tests run.
CLEAN = [
    ("2024-12-30", "SPY", 100, 101, 99, 100.5, 100.0, 1000),
    ("2024-12-31", "SPY", 200, 202, 198, 201.0, 200.0, 2000),
    ("2025-01-02", "SPY", 100, 101, 99, 100.0, 99.5, 1000),
    ("2025-01-02", "SPY", 100, 101, 99, 100.0, 99.5, 1000),
    ("2024-12-30", "QQQ", 100, 101, 99, 100.5, 101.0, 1000),
    ("2024-12-31", "QQQ", 200, 202, 198, 201.0, 201.0, 2000),
    ("2025-01-02", "QQQ", 100, 101, 99, 100.0, 100.5, 1000),
    (str(TODAY), "QQQ", 105, 109, 99, 102, 102.5, 1500),
    (str(TEN_DAYS_AGO), "SPY", 108, 120, 90, 105.0, 107.5, 2000),
]
SQL_DIR = Path(__file__).resolve().parents[1] / "sql" / "athena"


def run_sql(con: duckdb.DuckDBPyConnection, name: str) -> pd.DataFrame:
    return con.sql((SQL_DIR / name).read_text(encoding="utf-8")).df()


@pytest.fixture
def clean_df() -> pd.DataFrame:
    cols = ["trade_date", "ticker", "open", "high", "low", "close", "adj_close", "volume"]
    df = pd.DataFrame(CLEAN, columns=cols)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df


@pytest.fixture
def con(tmp_path, clean_df):
    root = tmp_path / "lake"
    export_parquet(clean_df, root)
    pattern = f"{root.as_posix()}/**/*.parquet"
    with duckdb.connect() as con:
        con.execute("CREATE SCHEMA qra")
        # A view cannot take ? parameters, so the path goes into the SQL text (it comes from tmp_path).
        con.execute(
            "CREATE VIEW qra.daily_market_prices AS "
            f"SELECT * FROM read_parquet('{pattern}', hive_partitioning = true)"
        )
        yield con


def test_coverage_counts_duplicates(con):
    df = run_sql(con, "coverage.sql")
    dup = (df["ticker"] == "SPY") & (df["year"] == 2025)

    assert dup.sum() == 1
    assert df.loc[dup, "n_rows"].item() == 2
    assert df.loc[dup, "n_days"].item() == 1
    assert df.loc[dup, "n_duplicates"].item() == 1
    assert len(df[~dup]) == 5
    assert (df.loc[~dup, "n_duplicates"] == 0).all()


def test_coverage_matches_pandas(con, clean_df):
    df = run_sql(con, "coverage.sql")

    expected = (
        clean_df.assign(year=clean_df["trade_date"].dt.year.astype("int64"))
        .groupby(["ticker", "year"])
        .agg(
            n_rows=("trade_date", "size"),
            n_days=("trade_date", "nunique"),
            n_duplicates=("trade_date", lambda s: s.size - s.nunique()),
            first_date=("trade_date", "min"),
            last_date=("trade_date", "max"),
        )
        .reset_index()
    )
    pd.testing.assert_frame_equal(df, expected)


def test_freshness_flags_stale_ticker(con):
    df = run_sql(con, "freshness.sql")
    qqq = df["ticker"] == "QQQ"
    spy = df["ticker"] == "SPY"

    assert qqq.sum() == 1 and spy.sum() == 1
    assert df.loc[qqq, "days_stale"].item() == 0
    assert not df.loc[qqq, "is_stale"].item()
    assert df.loc[spy, "days_stale"].item() == 10
    assert df.loc[spy, "is_stale"].item()


def test_create_table_uses_bucket_placeholder():
    ddl = (SQL_DIR / "create_table.sql").read_text(encoding="utf-8")
    buckets = re.findall(r"s3://([^/]+)/", ddl)

    assert buckets == ["YOUR_BUCKET", "YOUR_BUCKET"]
