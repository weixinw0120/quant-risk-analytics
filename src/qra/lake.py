"""Read-only analytics copy of daily_market_prices: Parquet partitioned by year, queried with DuckDB.

PostgreSQL stays the source of truth (keys, constraints, upserts). The Parquet files can be
deleted and regenerated at any time with ``qra export-parquet``.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import pyarrow
import pyarrow.parquet


def export_parquet(quotes: pd.DataFrame, root: str | Path) -> int:
    """Write quotes under root/year=YYYY/ and return the number of rows written.

    Each year partition that receives data is replaced as a whole, so re-running with the same
    quotes is idempotent. Pass every row of each year being written (a full snapshot):
    rows of that year that are missing from ``quotes`` are deleted.
    """
    with_year = quotes.assign(year=quotes["trade_date"].dt.year)
    table = pyarrow.Table.from_pandas(with_year, preserve_index=False)
    pyarrow.parquet.write_to_dataset(
        table,
        root_path=root,
        partition_cols=["year"],
        existing_data_behavior="delete_matching",
    )
    return table.num_rows


def coverage(root: str | Path, year: int) -> pd.DataFrame:
    """Trading days per ticker in one year: ticker, n_days, first_date, last_date (sorted by ticker)."""
    pattern = f"{Path(root).as_posix()}/**/*.parquet"
    return duckdb.sql(
        """
        SELECT ticker,
               count(*)        AS n_days,
               min(trade_date) AS first_date,
               max(trade_date) AS last_date
        FROM read_parquet(?, hive_partitioning = true)
        WHERE year = ?
        GROUP BY ticker
        ORDER BY ticker
        """,
        params=[pattern, year],
    ).df()
