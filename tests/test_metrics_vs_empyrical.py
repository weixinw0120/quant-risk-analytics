"""Cross-check qra.metrics against empyrical-reloaded (an independent implementation).

Where the two libraries agree, the formula and conventions match. Where they
differ, the test documents which convention explains the gap.
"""


import numpy as np
import pandas as pd
import pytest

from qra import metrics

ep = pytest.importorskip("empyrical")  # skip cleanly if empyrical is not installed

DATES = pd.bdate_range("2025-09-02", periods=250)
BASE_DATE = pd.Timestamp("2025-09-01")


def make_series(values) -> pd.Series:
    """Daily simple returns indexed by business days starting 2025-09-02."""
    values = list(values)
    return pd.Series(values, index=DATES[: len(values)], dtype=float)


Q1_SERIES = make_series([-0.02, 0.01, 0.03, -0.01])
RANDOM_SERIES = make_series(np.random.default_rng(42).normal(0.0004, 0.01, 250))

FIRST_DAY_LOSS_SERIES = make_series([-0.02, 0.01, 0.03, 0.01])


# ---------------------------------------------------------------------------
# ③ 用 Q1 的手算结果断言 qra（容差 1e-6）
# ---------------------------------------------------------------------------
def test_q1_hand_calculation():

    
    returns = metrics.cumulative_return(Q1_SERIES)
    annual_v = metrics.annualized_volatility(Q1_SERIES)
    nav = metrics.nav_series(Q1_SERIES,BASE_DATE)
    max_drawdown = metrics.max_drawdown(nav)

    assert returns == pytest.approx( 0.009299,abs=1e-6), f"{returns}"
    assert annual_v == pytest.approx(0.351994,abs=1e-6), f"{annual_v}"
    assert max_drawdown == pytest.approx( -0.02,abs=1e-6), f"{max_drawdown}"


 
# --------------------------------------------- ------------------------------
# ② qra 与 empyrical 逐项对照
#    empyrical 函数：ep.cum_returns_final(r)、ep.annual_volatility(r, period="daily")、
#    ep.max_drawdown(r)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
"series",
[(Q1_SERIES),(FIRST_DAY_LOSS_SERIES),(RANDOM_SERIES)],ids=["q1", "first_day_loss", "random"]
)
def test_cumulative_return_matches_empyrical(series):
    returns = metrics.cumulative_return(series)



    returns_ep = ep.cum_returns_final(series)
    
  
    assert returns == pytest.approx( returns_ep,rel=1e-12), f"returns:{returns},returns_ep:{returns_ep}"
    


@pytest.mark.parametrize(
"series",
[Q1_SERIES,FIRST_DAY_LOSS_SERIES,RANDOM_SERIES],ids=["q1", "first_day_loss", "random"]
)
def test_annualized_volatility_matches_empyrical(series):
    annual_v = metrics.annualized_volatility(series)
    annual_v_ep = ep.annual_volatility(series,period="daily")
    assert annual_v == pytest.approx( annual_v_ep,rel=1e-12), f"{annual_v_ep}"
@pytest.mark.parametrize(
"series",
[Q1_SERIES,FIRST_DAY_LOSS_SERIES,RANDOM_SERIES],ids=["q1", "first_day_loss", "random"]
)
def test_max_drawdown_matches_empyrical(series):
    nav = metrics.nav_series(series,BASE_DATE)
    max_drawdown = metrics.max_drawdown(nav)
    max_drawdown_ep = ep.max_drawdown(series)
    assert max_drawdown ==pytest.approx(max_drawdown_ep,rel=1e-12), f"{max_drawdown_ep}"
    
    
