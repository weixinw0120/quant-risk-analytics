"""Moving-block bootstrap confidence interval for the mean daily return.

Daily returns are not independent: they show short-term autocorrelation and
volatility clustering, and an IID bootstrap that resamples single days would
destroy both. The moving-block bootstrap resamples contiguous blocks of
``block_len`` days instead, so the dependence inside each block is kept. The
interval is the percentile interval of the bootstrap means, in daily units; the
point estimate is the sample mean itself. The default block length is the rule
of thumb ``ceil(n ** (1/3))``, and the same seed always gives the same interval.
"""

import numbers

import numpy as np
import pandas as pd

from qra import metrics


def default_block_len(n: int) -> int:
    """Rule-of-thumb block length ``ceil(n ** (1/3))``; 4023 days -> 16, 75 days -> 5."""
    if n < 1:
        raise ValueError(f"n must be >= 1, got {n}")
    return int(np.ceil(n ** (1 / 3)))


def moving_block_indices(n: int, block_len: int, n_boot: int, rng: np.random.Generator) -> np.ndarray:
    """Return an ``(n_boot, n)`` array of resampled positions.

    Each row concatenates ``ceil(n / block_len)`` blocks of consecutive positions
    whose starts are drawn uniformly from ``0 .. n - block_len``, then truncates
    the row to length ``n``.
    """
    if not (1 <= block_len <= n):
        raise ValueError(f"block_len must be in [1, {n}], got {block_len}")
    if not (n_boot >= 1):
        raise ValueError(f"n_boot must be >= 1, got {n_boot}")
    size = int(np.ceil(n / block_len))
    random_i = rng.integers(0, n - block_len + 1, size=(n_boot, size))
    L_a = np.arange(block_len)
    res = random_i[:, :, None] + L_a
    res = res.reshape(n_boot, -1)[:, :n]
    return res


def mean_ci(
    returns: pd.Series,
    block_len: int | None = None,
    n_boot: int = 2000,
    level: float = 0.95,
    seed: int = 0,
) -> tuple[float, float, float]:
    """Return ``(sample mean, lower bound, upper bound)`` of the mean daily return.

    All three values are in daily units. ``block_len=None`` uses
    ``default_block_len(len(returns))``.
    """

    metrics.validate_returns(returns)
    if not (0 < level < 1):
        raise ValueError(f"level must be in (0, 1), got {level}")
    n = len(returns)
    rng = np.random.default_rng(seed)

    if block_len is None:
        block_len = default_block_len(n)

    if not isinstance(block_len, numbers.Integral):
        raise TypeError(f"block_len must be an integer, got {block_len!r}")
    B_indices = moving_block_indices(n, block_len, n_boot, rng)
    r = returns.to_numpy()
    boots_mean = r[B_indices].mean(axis=1)
    lo, hi = np.quantile(boots_mean, q=(1 - level) / 2), np.quantile(boots_mean, q=(1 + level) / 2)
    return (returns.mean(), lo, hi)
