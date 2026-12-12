import numpy as np
import pandas as pd
import pytest

from qra.bootstrap import default_block_len
from qra.cli import build_parser
from qra.portfolio import buy_and_hold_returns, rebalanced_returns, simple_returns
from qra.report import mean_return_ci_table, performance_table, strategy_returns

SEED = 12


@pytest.fixture
def rng():
    return np.random.default_rng(SEED)


DATES = pd.bdate_range("2025-09-02", periods=252)


@pytest.fixture
def prices(rng):
    values = rng.normal(0.0005, 0.01, size=252)
    values_qqq = rng.normal(0.0008, 0.01, size=252)
    spy_prices = 705 * np.cumprod(1 + values)
    qqq_prices = 640 * np.cumprod(1 + values_qqq)
    prices = pd.DataFrame({"SPY": spy_prices, "QQQ": qqq_prices}, index=DATES)
    return prices


def test_strategy_returns_order_and_labels(prices):
    # Both report tables take their rows from strategy_returns, so comparing the two tables
    # cannot catch a swapped row order or a label attached to the wrong series.
    weights = {"SPY": 0.5, "QQQ": 0.5}
    series = strategy_returns(prices, weights, "SPY")
    rebalance, buy_hold = "50% SPY / 50% QQQ (daily rebalance)", "50% SPY / 50% QQQ (buy and hold)"

    assert list(series) == ["SPY", rebalance, buy_hold]
    pd.testing.assert_series_equal(series["SPY"], simple_returns(prices[["SPY"]])["SPY"])
    pd.testing.assert_series_equal(series[rebalance], rebalanced_returns(prices, weights))
    pd.testing.assert_series_equal(series[buy_hold], buy_and_hold_returns(prices, weights))


def test_mean_ci_table_same_index_as_performance_table(prices):
    weights = dict(zip(["SPY", "QQQ"], [0.5, 0.5]))
    bench = simple_returns(prices[["SPY"]])["SPY"]
    p_table = performance_table(prices, weights, "SPY")
    ci_table = mean_return_ci_table(prices, weights, "SPY")

    pd.testing.assert_index_equal(p_table.index, ci_table.index)
    assert (ci_table["ci_low"] <= ci_table["ann_mean_return"]).all()
    assert (ci_table["ci_high"] >= ci_table["ann_mean_return"]).all()
    assert ci_table.attrs["block_len"] == default_block_len(len(bench))


def test_mean_is_annualized(prices):
    weights = dict(zip(["SPY", "QQQ"], [0.5, 0.5]))
    returns = strategy_returns(prices, weights, "SPY")
    ci_table = mean_return_ci_table(prices, weights, "SPY")
    for k, r in returns.items():
        mean = r.mean()
        ann_mean = mean * 252
        actual_mean = ci_table.loc[k]["ann_mean_return"]
        assert actual_mean == ann_mean


def test_cli_report_ci_arguments():
    argv = [
        "report",
        "--tickers",
        "SPY",
        "QQQ",
        "--weights",
        "0.5",
        "0.5",
        "--start",
        "2010-01-01",
        "--end",
        "2025-12-31",
    ]

    args = build_parser().parse_args(argv)
    assert not args.ci
    assert args.block_len is None
    assert args.n_boot == 2000
    assert args.seed == 0

    args = build_parser().parse_args([*argv, "--ci", "--block-len", "5"])
    assert args.ci
    assert args.block_len == 5
    assert args.n_boot == 2000
    assert args.seed == 0
