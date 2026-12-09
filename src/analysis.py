"""Small helpers shared by the notebooks and the app. Kept deliberately simple."""
import pathlib

import numpy as np
import pandas as pd

EXPORTS = pathlib.Path(__file__).resolve().parent.parent / "data" / "exports"
BALANCE_THRESHOLD = 3      # average bikes per window; below this a station counts as balanced
STRONG_THRESHOLD = 5       # "clearly imbalanced" station / station-day

TYPE_ORDER = ["Morning drain", "Balanced", "Morning fill"]
TYPE_COLORS = {"Morning drain": "#d95f02", "Balanced": "#9e9e9e", "Morning fill": "#1b7bbf"}


def load():
    daily = pd.read_parquet(EXPORTS / "station_window_daily.parquet")
    stations = pd.read_parquet(EXPORTS / "stations.parquet")
    profile = pd.read_parquet(EXPORTS / "station_hourly_profile.parquet")
    return daily, stations, profile


def station_means(daily, win, start=None, end=None, weekday=True):
    """Average net flow per station in one window, over the days the station was active."""
    d = daily[(daily.win == win) & (daily.weekday == weekday)]
    if start is not None:
        d = d[d.date >= pd.Timestamp(start)]
    if end is not None:
        d = d[d.date <= pd.Timestamp(end)]
    return d.groupby("station_id").net.mean()


def label_type(am_mean, threshold=BALANCE_THRESHOLD):
    """Morning drain: loses bikes in the morning. Morning fill: gains bikes. Else balanced."""
    out = pd.Series("Balanced", index=am_mean.index)
    out[am_mean <= -threshold] = "Morning drain"
    out[am_mean >= threshold] = "Morning fill"
    return pd.Categorical(out, categories=TYPE_ORDER, ordered=True)


def station_summary(daily, stations):
    """One row per station: typical weekday morning and evening net flow, and its type."""
    am, pm = station_means(daily, "AM"), station_means(daily, "PM")
    out = stations.set_index("station_id").join(pd.DataFrame({"am_net": am, "pm_net": pm})).dropna()
    out["type"] = label_type(out.am_net).astype(str)
    out["color"] = out["type"].map(TYPE_COLORS)
    return out.reset_index()
