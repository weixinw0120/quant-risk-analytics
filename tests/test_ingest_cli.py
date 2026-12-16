import datetime as dt

import pandas as pd
import pytest

from qra.cli import main
from qra.db import QUOTE_COLUMNS
from qra.ingest import to_rows


@pytest.fixture
def yf_frame():
    # yfinance returns a tz-aware index in exchange time.
    idx = pd.DatetimeIndex(["2025-03-21", "2025-03-24"]).tz_localize("America/New_York")
    return pd.DataFrame(
        {
            "Open": [560.0, 570.0],
            "High": [565.0, 575.0],
            "Low": [555.0, 568.0],
            "Close": [563.98, 574.08],
            "Adj Close": [557.0, 567.0],
            "Volume": [1_000_000, 900_000],
            "Dividends": [1.696, 0.0],
            "Stock Splits": [0.0, 0.0],
        },
        index=idx,
    )


def test_to_rows_matches_db_column_order(yf_frame):
    rows = to_rows(yf_frame, "SPY")
    assert len(rows) == 2
    assert len(rows[0]) == len(QUOTE_COLUMNS)
    assert rows[0][:2] == (dt.date(2025, 3, 21), "SPY")
    assert rows[0][QUOTE_COLUMNS.index("dividends")] == pytest.approx(1.696)
    assert isinstance(rows[0][QUOTE_COLUMNS.index("volume")], int)


def test_to_rows_rejects_empty_download():
    with pytest.raises(ValueError, match="no rows"):
        to_rows(pd.DataFrame(), "SPY")


def test_demo_runs_offline(capsys):
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "-1.00%" in out and "-10.00%" in out


def test_nan_close_is_rejected(yf_frame):
    yf_frame.loc["2025-03-24 00:00:00-04:00", "Close"] = pd.NA

    with pytest.raises(ValueError) as e:
        to_rows(yf_frame, "SPY")

    assert "SPY" in str(e.value) and "2025-03-24" in str(e.value)


def test_nan_the_database_would_accept_is_rejected_with_every_bad_date(yf_frame):
    # PostgreSQL sorts NaN above every number, so these two rows would pass all CHECK constraints.
    yf_frame.iloc[0, yf_frame.columns.get_loc("High")] = float("nan")
    yf_frame.iloc[1, yf_frame.columns.get_loc("Adj Close")] = float("nan")

    with pytest.raises(ValueError, match="SPY.*2025-03-21, 2025-03-24"):
        to_rows(yf_frame, "SPY")


def test_nan_in_an_unused_column_is_ignored(yf_frame):
    # yfinance adds a "Capital Gains" column for ETFs; it is never stored.
    yf_frame["Capital Gains"] = float("nan")
    assert len(to_rows(yf_frame, "SPY")) == 2
