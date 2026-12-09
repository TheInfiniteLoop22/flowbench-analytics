"""The plan for a given day must only use earlier days. We check this by changing every
value from day D onward and confirming that the plan scores for day D do not move."""
import numpy as np
import pandas as pd

from src.plan import plan_scores


def make(seed=0, n_days=60, n_st=15):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2026-01-05", periods=n_days)
    cols = [f"s{i}" for i in range(n_st)]
    net = pd.DataFrame(rng.normal(0, 5, (n_days, n_st)).round(), index=idx, columns=cols)
    vol = pd.DataFrame(rng.integers(5, 80, (n_days, n_st)).astype(float), index=idx, columns=cols)
    return net, vol


def test_scores_for_day_d_ignore_day_d_and_later():
    net, vol = make()
    D = net.index[40]
    base, _ = plan_scores(net, vol)
    net2, vol2 = net.copy(), vol.copy()
    net2.loc[net2.index >= D] += 1000          # wreck everything from D onward
    vol2.loc[vol2.index >= D] += 1000
    changed, _ = plan_scores(net2, vol2)
    for name in base:
        pd.testing.assert_series_equal(base[name].loc[D], changed[name].loc[D], check_names=False)


def test_recent_plan_uses_only_same_weekday():
    net, vol = make()
    D = net.index[40]
    base, _ = plan_scores(net, vol)
    net2 = net.copy()
    other_weekday = (net2.index.dayofweek != D.dayofweek) & (net2.index < D)
    net2.loc[other_weekday] += 1000            # change only other weekdays before D
    changed, _ = plan_scores(net2, vol)
    pd.testing.assert_series_equal(base["Last 4 same weekdays"].loc[D],
                                   changed["Last 4 same weekdays"].loc[D], check_names=False)
