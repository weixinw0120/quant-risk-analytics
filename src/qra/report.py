"""Build the benchmark-vs-portfolio performance table from a price panel."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from qra.bootstrap import default_block_len, mean_ci
from qra.metrics import performance_summary
from qra.portfolio import buy_and_hold_returns, rebalanced_returns, simple_returns


def strategy_returns(
    prices: pd.DataFrame, weights: Mapping[str, float], benchmark: str
) -> dict[str, pd.Series]:
    """Daily returns of the benchmark, the daily-rebalanced portfolio and the buy-and-hold
    portfolio, in that order; the keys are the row labels of the report tables."""
    label = " / ".join(f"{w:.0%} {t}" for t, w in weights.items())
    return {
        benchmark: simple_returns(prices[[benchmark]])[benchmark],
        f"{label} (daily rebalance)": rebalanced_returns(prices, weights),
        f"{label} (buy and hold)": buy_and_hold_returns(prices, weights),
    }


def performance_table(
    prices: pd.DataFrame,
    weights: Mapping[str, float],
    benchmark: str,
    expected_return_days: int | None = None,
) -> pd.DataFrame:
    """One row per strategy; columns are decimal metrics.

    The first row of ``prices`` is the base date (NAV = 1); returns start on the
    second row. ``expected_return_days`` guards against silently shortened
    windows, e.g. a trading day missing for every ticker.
    """
    base_date = prices.index[0]
    bench = simple_returns(prices[[benchmark]])[benchmark]
    if expected_return_days is not None and len(bench) != expected_return_days:
        raise ValueError(f"expected {expected_return_days} return days, got {len(bench)}")

    series = strategy_returns(prices, weights, benchmark)
    table = pd.DataFrame({name: performance_summary(r, base_date) for name, r in series.items()}).T
    table.index.name = "strategy"
    table.attrs.update(base_date=base_date, start=bench.index[0], end=bench.index[-1], days=len(bench))
    return table


def mean_return_ci_table(
    prices: pd.DataFrame,
    weights: Mapping[str, float],
    benchmark: str,
    block_len: int | None = None,
    n_boot: int = 2000,
    level: float = 0.95,
    seed: int = 0,
) -> pd.DataFrame:
    """One row per strategy (same index as ``performance_table``): the annualized mean
    daily return and its moving-block bootstrap percentile interval.

    All three columns are the daily figure × 252 (arithmetic mean, not the cumulative
    return). Every row uses the same block length; ``block_len=None`` means
    ``default_block_len(days)``. ``table.attrs`` records the block length actually used,
    ``n_boot``, ``level``, ``seed`` and ``days``.
    """
    series = strategy_returns(prices, weights, benchmark)
    days = len(series[benchmark])
    used_block_len = default_block_len(days) if block_len is None else block_len
    table = pd.DataFrame(
        {
            name: mean_ci(r, block_len=used_block_len, n_boot=n_boot, level=level, seed=seed)
            for name, r in series.items()
        }
    ).T
    table = table * 252
    table.columns = ["ann_mean_return", "ci_low", "ci_high"]
    table.index.name = "strategy"
    table.attrs.update(block_len=used_block_len, n_boot=n_boot, level=level, seed=seed, days=days)
    return table
