"""Parquet export and DuckDB coverage query. Offline: a hand-made frame written to tmp_path."""

import hashlib

import pandas as pd
import pytest

from qra.lake import coverage, export_parquet

# Two tickers across a year boundary, so the export must create two partitions.
# adj_close differs on every row, so a row mix-up on read-back cannot go unnoticed.
CLEAN = [
    ("2024-12-30", "SPY", 100, 101, 99, 100.5, 100.0, 1000),
    ("2024-12-31", "SPY", 200, 202, 198, 201.0, 200.0, 2000),
    ("2025-01-02", "SPY", 100, 101, 99, 100.0, 99.5, 1000),
    ("2024-12-30", "QQQ", 100, 101, 99, 100.5, 101.0, 1000),
    ("2024-12-31", "QQQ", 200, 202, 198, 201.0, 201.0, 2000),
    ("2025-01-02", "QQQ", 100, 101, 99, 100.0, 100.5, 1000),
]


@pytest.fixture
def quotes() -> pd.DataFrame:
    cols = ["trade_date", "ticker", "open", "high", "low", "close", "adj_close", "volume"]
    df = pd.DataFrame(CLEAN, columns=cols)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df


@pytest.fixture
def root(tmp_path):
    return tmp_path / "lake"


def _sorted(df: pd.DataFrame) -> pd.DataFrame:
    return df.sort_values(["trade_date", "ticker"]).reset_index(drop=True)


def test_read_back_equals_written(quotes, root):
    n = export_parquet(quotes, root)
    back = pd.read_parquet(root)

    assert n == len(back) == len(quotes)
    expected, back = _sorted(quotes), _sorted(back)
    pd.testing.assert_series_equal(back["trade_date"], expected["trade_date"], check_dtype=False)
    pd.testing.assert_series_equal(back["adj_close"], expected["adj_close"])


def test_one_directory_per_year(quotes, root):
    export_parquet(quotes, root)

    assert (root / "year=2024").is_dir()
    assert (root / "year=2025").is_dir()


def test_export_is_idempotent(quotes, root):
    export_parquet(quotes, root)
    export_parquet(quotes, root)

    assert len(pd.read_parquet(root)) == len(quotes)


def test_coverage_matches_pandas(quotes, root):
    export_parquet(quotes, root)
    got = coverage(root, 2024)

    in_year = quotes[quotes["trade_date"].dt.year == 2024]
    expected = (
        in_year.groupby("ticker")
        .agg(
            n_days=("trade_date", "size"),
            first_date=("trade_date", "min"),
            last_date=("trade_date", "max"),
        )
        .reset_index()
    )
    pd.testing.assert_frame_equal(got, expected, check_dtype=False)
    assert (got["last_date"] < "2025-01-01").all()


def test_export_twice_same_file(quotes, root):
    export_parquet(quotes, root)
    file_path_md5_dict = {}
    for f_path in root.rglob("*.parquet"):
        relative_path = f_path.relative_to(root).as_posix()
        key = relative_path
        with open(f_path, "rb") as f:
            file_path_md5_dict[key] = hashlib.file_digest(f, "md5").hexdigest()

    export_parquet(quotes, root)
    file_path_md5_dict2 = {}
    for f_path in root.rglob("*.parquet"):
        relative_path = f_path.relative_to(root).as_posix()
        key = relative_path
        with open(f_path, "rb") as f:
            file_path_md5_dict2[key] = hashlib.file_digest(f, "md5").hexdigest()
    assert file_path_md5_dict.keys() == {"year=2024/part-0.parquet", "year=2025/part-0.parquet"}
    assert file_path_md5_dict2.keys() == {"year=2024/part-0.parquet", "year=2025/part-0.parquet"}
    assert file_path_md5_dict == file_path_md5_dict2
