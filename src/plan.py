"""The standing rebalancing plan, its backtest, and nearby-station pairing.

The plan is a plain rule, not a model:
    "Rank stations by the average |net flow| of the same station and window over
     the previous 4 same weekdays. The top K is the shortlist."

Every plan for a given day only uses days BEFORE it (leak-free backtest).

Run to export the app/README files:   python -m src.plan
"""
import json

import numpy as np
import pandas as pd

from src.analysis import EXPORTS, STRONG_THRESHOLD, load, station_summary

EVAL_START = "2025-10-13"     # first date every weekday has 4 earlier same-weekdays to learn from
PLAN_NAMES = ["Busiest stations", "Long-run average", "Last 4 same weekdays"]


def window_matrices(daily, win):
    """Weekday-only matrices (dates x stations): actual net flow and total trips."""
    d = daily[(daily.win == win) & daily.weekday]
    net = d.pivot(index="date", columns="station_id", values="net").sort_index()
    vol = (d.assign(vol=d.inflow + d.outflow)
            .pivot(index="date", columns="station_id", values="vol").sort_index())
    return net, vol


def plan_scores(net, vol):
    """Predicted net flow (signed) and ranking score for each plan, per date and station.
    Each row only uses earlier dates."""
    dow = net.index.dayofweek
    # Plan 3: average of the same station on the previous 4 same weekdays
    recent = net.groupby(dow).transform(lambda g: g.shift(1).rolling(4, min_periods=4).mean())
    # Plan 2: everything seen so far, equally weighted
    longrun = net.shift(1).expanding(min_periods=20).mean()
    # Plan 1: naive operator rule, visit the stations with the most trips so far
    busiest = vol.shift(1).expanding(min_periods=20).mean()
    return {"Busiest stations": busiest, "Long-run average": longrun.abs(),
            "Last 4 same weekdays": recent.abs()}, recent


def backtest(net, vol, K=50, start=EVAL_START):
    """Imbalance captured and hit rate, per date, for each plan and the perfect-knowledge plan."""
    scores, _ = plan_scores(net, vol)
    actual = net.fillna(0).abs()
    rows = []
    for date in actual.index[actual.index >= pd.Timestamp(start)]:
        a = actual.loc[date].values
        oracle_idx = np.argpartition(-a, K)[:K]
        oracle_total = a[oracle_idx].sum()
        if oracle_total == 0:
            continue
        for name in PLAN_NAMES:
            s = np.nan_to_num(scores[name].loc[date].values, nan=-1.0)
            idx = np.argpartition(-s, K)[:K]
            rows.append((date, name, a[idx].sum() / oracle_total, len(set(idx) & set(oracle_idx)) / K))
    return pd.DataFrame(rows, columns=["date", "plan", "captured", "hit_rate"])


def haversine_km(lat1, lon1, lat2, lon2):
    a = (np.sin(np.radians(lat2 - lat1) / 2) ** 2
         + np.cos(np.radians(lat1)) * np.cos(np.radians(lat2)) * np.sin(np.radians(lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * np.arcsin(np.sqrt(a))


def pair_stations(shortlist, coords, capacity=20, max_km=1.5):
    """Greedy pairing for one day's shortlist.

    shortlist: Series (station_id -> predicted net flow); negative = needs bikes, positive = needs pickup.
    coords:    DataFrame indexed by station_id with lat, lon.
    Starting with the station in greatest need, take bikes from the nearest station that has surplus,
    within max_km, moving at most `capacity` bikes per move. Simple greedy matching, not optimal routing.
    """
    need = (-shortlist[shortlist < 0]).sort_values(ascending=False)       # bikes each station is short
    spare = shortlist[shortlist > 0].astype(float).copy()                 # bikes each station has too many
    moves = []
    for sink, short in need.items():
        remaining = short
        while remaining >= 1 and len(spare[spare >= 1]) > 0:
            cand = spare[spare >= 1]
            km = haversine_km(coords.loc[sink, "lat"], coords.loc[sink, "lon"],
                              coords.loc[cand.index, "lat"].values, coords.loc[cand.index, "lon"].values)
            j = int(np.argmin(km))
            if km[j] > max_km:
                break
            src = cand.index[j]
            n = int(min(remaining, cand.iloc[j], capacity))
            moves.append({"from_station": src, "to_station": sink, "bikes": n, "km": round(float(km[j]), 2)})
            spare[src] -= n
            remaining -= n
    return pd.DataFrame(moves, columns=["from_station", "to_station", "bikes", "km"])


def main():
    daily, stations, _ = load()
    coords = stations.set_index("station_id")[["lat", "lon"]]
    results, tops, summary = [], [], {}
    for win in ["AM", "PM"]:
        net, vol = window_matrices(daily, win)
        bt = backtest(net, vol)
        bt["win"] = win
        results.append(bt)
        # top-100 shortlist of the proposed plan for the app's dispatch page
        _, recent = plan_scores(net, vol)
        for date in net.index[net.index >= pd.Timestamp(EVAL_START)]:
            p = recent.loc[date].dropna()
            top = p.reindex(p.abs().sort_values(ascending=False).index)[:100]
            tops.append(pd.DataFrame({"date": date, "win": win, "rank": range(1, len(top) + 1),
                                      "station_id": top.index, "predicted_net": top.values.round(1),
                                      "actual_net": net.loc[date, top.index].fillna(0).values}))
    bt = pd.concat(results, ignore_index=True)
    bt.to_parquet(EXPORTS / "plan_backtest.parquet", index=False)
    pd.concat(tops, ignore_index=True).to_parquet(EXPORTS / "dispatch_top100.parquet", index=False)
    s = bt.groupby(["win", "plan"])[["captured", "hit_rate"]].mean().round(3)
    print(s)
    # sensitivity of the morning result to the shortlist size
    net_am, vol_am = window_matrices(daily, "AM")
    sens = {}
    for K in [20, 50, 100, 200]:
        g = backtest(net_am, vol_am, K=K).groupby("plan").captured.mean().round(3)
        sens[str(K)] = g.to_dict()
    summary["k_sensitivity_am"] = sens
    station_summary(daily, stations).to_parquet(EXPORTS / "station_summary.parquet", index=False)
    summary["backtest_mean"] = {f"{w}|{p}": v for (w, p), v in s.to_dict("index").items()}
    (EXPORTS / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
