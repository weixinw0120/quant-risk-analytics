import numpy as np
import pandas as pd
import pytest

from qra.bootstrap import default_block_len, mean_ci, moving_block_indices

SEED = 12


@pytest.fixture
def rng():
    return np.random.default_rng(SEED)


def test_idx_coverage(rng):
    b_indice = moving_block_indices(400, 3, 5000, rng)
    assert 399 in b_indice
    for indices in b_indice:
        d = np.diff(indices)
        pos = np.arange(len(indices) - 1)
        in_row = pos % 3 != 2

        assert (d[in_row] == 1).all()


def test_idx_shape(rng):
    b_indice = moving_block_indices(400, 3, 5000, rng)
    assert b_indice.shape == (5000, 400)
    assert b_indice.max() < 400
    assert b_indice.min() >= 0


def test_block_length_equal_n(rng):

    sample_returns = pd.Series(rng.uniform(-2, 2, size=400))
    mean = sample_returns.mean()
    b_indice = moving_block_indices(400, 400, 1000, rng)
    for indices in b_indice:
        assert (indices == np.arange(400)).all()
    mean_sample, lo_s, hi_s = mean_ci(sample_returns, block_len=400, n_boot=1000, level=0.95, seed=12)
    assert np.isclose(mean_sample, mean)
    assert lo_s == hi_s
    constant_return = pd.Series(np.ones(400) * 1.5)
    _, lo, hi = mean_ci(constant_return, block_len=3, n_boot=1000, level=0.95, seed=12)
    assert lo == 1.5
    assert hi == 1.5


def test_horizontal_and_vertical_move(rng):
    sample_returns = pd.Series(rng.uniform(-2, 2, size=400))
    _, lo, hi = mean_ci(sample_returns, block_len=5, n_boot=1000, level=0.95, seed=12)

    sample_returns_horizontal_move = sample_returns + 3
    _, lo_h, hi_h = mean_ci(sample_returns_horizontal_move, block_len=5, n_boot=1000, level=0.95, seed=12)

    assert lo_h == pytest.approx(lo + 3)
    assert hi_h == pytest.approx(hi + 3)
    sample_returns_vertical_move = sample_returns * 2
    _, lo_v, hi_v = mean_ci(sample_returns_vertical_move, block_len=5, n_boot=1000, level=0.95, seed=12)

    assert lo_v == pytest.approx(lo * 2)
    assert hi_v == pytest.approx(hi * 2)


def test_same_seed_same_result(rng):
    sample_returns = pd.Series(rng.uniform(-2, 2, size=400))
    mean, lo, hi = mean_ci(sample_returns, block_len=5, n_boot=100, level=0.95, seed=12)
    mean1, lo1, hi1 = mean_ci(sample_returns, block_len=5, n_boot=100, level=0.95, seed=12)

    _, lo_d, hi_d = mean_ci(sample_returns, block_len=5, n_boot=100, level=0.95, seed=33)

    assert mean == mean1
    assert lo == lo1
    assert hi == hi1

    assert lo != pytest.approx(lo_d)
    assert hi != pytest.approx(hi_d)


def test_normal_distribution(rng):
    normal = pd.Series(rng.normal(loc=0, scale=1, size=500))
    mean, lo, hi = mean_ci(normal, block_len=3, n_boot=1000, level=0.95, seed=12)

    assert lo < mean < hi


def test_higher_level_gives_wider_interval(rng):
    sample_returns = pd.Series(rng.normal(loc=0, scale=1, size=400))
    _, lo50, hi50 = mean_ci(sample_returns, block_len=5, n_boot=1000, level=0.5, seed=12)
    _, lo95, hi95 = mean_ci(sample_returns, block_len=5, n_boot=1000, level=0.95, seed=12)

    assert lo95 < lo50 < hi50 < hi95


@pytest.mark.parametrize(
    argnames=("n", "block_len", "n_boot", "level", "has_nan"),
    argvalues=(
        [400, 0, 1000, 0.95, False],
        [400, 500, 1000, 0.95, False],
        [400, 3, 1000, 1.0, False],
        [400, 3, 1000, 0.95, True],
        [400, 3, 0, 0.95, False],
    ),
    ids=["block_len_zero", "block_len_greater_n", "illegal_level", "has_nan", "zero_n_boot"],
)
def test_invalid_input(rng, n, block_len, n_boot, level, has_nan):
    sample_returns = pd.Series(rng.uniform(-2, 2, size=n))
    if has_nan:
        sample_returns.iloc[0] = pd.NA

    with pytest.raises(ValueError):
        _, _, _ = mean_ci(sample_returns, block_len=block_len, n_boot=n_boot, level=level, seed=12)


def test_default_block_len():
    assert default_block_len(4023) == 16
    assert default_block_len(75) == 5
    assert default_block_len(1) == 1


def test_small_l(rng):
    sample_returns = pd.Series(rng.uniform(-2, 2, size=400))
    mean, _, _ = mean_ci(sample_returns, block_len=2, n_boot=100, level=0.95, seed=12)
    assert sample_returns.mean() == pytest.approx(mean)


def test_block_len_none(rng):
    sample_returns = pd.Series(rng.uniform(-2, 2, size=400))
    mean, lo, hi = mean_ci(sample_returns, block_len=None, n_boot=100, level=0.95, seed=12)

    default_b = default_block_len(400)
    mean_b, lo_b, hi_b = mean_ci(sample_returns, block_len=default_b, n_boot=100, level=0.95, seed=12)
    assert mean_b == pytest.approx(mean)
    assert lo_b == pytest.approx(lo)
    assert hi_b == pytest.approx(hi)
