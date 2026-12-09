"""Build the analysis tables from the warehouse (NYC only).

Run once:   python -m src.build_table

Writes three small files to data/exports/:
  station_window_daily.parquet   one row per station x day x rush window
  stations.parquet               one row per station (id, name, lat, lon)
  station_hourly_profile.parquet average weekday net flow per station x hour of day

Definitions
  net flow = bikes that arrived - bikes that left (per station, per window)
  AM window = 06:00-10:00, PM window = 16:00-20:00
  weekday   = not a weekend and not a holiday
"""
import pathlib

import numpy as np
import pandas as pd

from src.db import read_sql

OUT = pathlib.Path(__file__).resolve().parent.parent / "data" / "exports"
MIN_RUSH_TRIPS = 200          # drop stations with fewer rush-window trips over the whole year
MERGE_WITHIN_KM = 0.35        # two IDs with the same name this close are one physical station
NOT_PUBLIC = r"charging|^lab\b|-lab|^shop\b|depot"   # depots, labs, test stations


def haversine_km(lat1, lon1, lat2, lon2):
    a = (np.sin(np.radians(lat2 - lat1) / 2) ** 2
         + np.cos(np.radians(lat1)) * np.cos(np.radians(lat2)) * np.sin(np.radians(lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * np.arcsin(np.sqrt(a))


def load_stations():
    st = read_sql("SELECT station_id, name, lat, lon FROM warehouse.dim_station WHERE city = 'new_york'")
    drop = st.name.str.contains(NOT_PUBLIC, case=False, regex=True)
    print(f"excluding {drop.sum()} non-public stations: {list(st[drop].name)}")
    return st[~drop].reset_index(drop=True)


def canonical_ids(st):
    """Map every station_id to one canonical id. IDs that share a name and sit
    within MERGE_WITHIN_KM are the same physical station that was re-issued an ID."""
    mapping = {sid: sid for sid in st.station_id}
    merged = 0
    for name, g in st[st.duplicated("name", keep=False)].groupby("name"):
        g = g.sort_values("station_id")
        first = g.iloc[0]
        for _, r in g.iloc[1:].iterrows():
            if haversine_km(first.lat, first.lon, r.lat, r.lon) <= MERGE_WITHIN_KM:
                mapping[r.station_id] = first.station_id
                merged += 1
    print(f"merged {merged} duplicate IDs into their physical station")
    return mapping


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    st = load_stations()
    canon = canonical_ids(st)
    st["cid"] = st.station_id.map(canon)

    cal = read_sql("SELECT date, is_weekend, is_holiday FROM warehouse.dim_time")
    cal["date"] = pd.to_datetime(cal["date"])
    cal["weekday"] = ~(cal.is_weekend | cal.is_holiday)

    # 1. rush-window flows per station and day
    raw = read_sql("""
        SELECT b.station_id, b.hour::date AS date,
               CASE WHEN extract(hour FROM b.hour) BETWEEN 6 AND 9 THEN 'AM' ELSE 'PM' END AS win,
               sum(b.inflow)::int AS inflow, sum(b.outflow)::int AS outflow
        FROM warehouse.station_hourly_balance b
        JOIN warehouse.dim_station s USING (station_id)
        WHERE s.city = 'new_york' AND extract(hour FROM b.hour) IN (6,7,8,9,16,17,18,19)
        GROUP BY 1, 2, 3""")
    raw["date"] = pd.to_datetime(raw["date"])
    raw["cid"] = raw.station_id.map(canon)
    raw = raw.dropna(subset=["cid"])          # excluded (non-public) stations
    raw = raw.groupby(["cid", "date", "win"], as_index=False)[["inflow", "outflow"]].sum()

    # 2. keep stations with enough rush-window activity
    rush_trips = raw.groupby("cid")[["inflow", "outflow"]].sum().sum(axis=1)
    keep = rush_trips[rush_trips >= MIN_RUSH_TRIPS].index
    print(f"stations kept: {len(keep)} of {raw.cid.nunique()} (>= {MIN_RUSH_TRIPS} rush-window trips)")
    raw = raw[raw.cid.isin(keep)]

    # 3. zero-fill: a station with no trips in a window had net flow 0, not "missing".
    #    Only between its first and last active day, so it is not assumed to exist before it opened.
    span = read_sql("""
        SELECT b.station_id, min(b.hour)::date AS d0, max(b.hour)::date AS d1
        FROM warehouse.station_hourly_balance b JOIN warehouse.dim_station s USING (station_id)
        WHERE s.city = 'new_york' GROUP BY 1""")
    span["cid"] = span.station_id.map(canon)
    span = span[span.cid.isin(keep)].groupby("cid").agg(d0=("d0", "min"), d1=("d1", "max"))
    span["d0"], span["d1"] = pd.to_datetime(span.d0), pd.to_datetime(span.d1)
    all_days = pd.date_range(cal.date.min(), cal.date.max())
    parts = []
    for cid, r in span.iterrows():
        days = all_days[(all_days >= r.d0) & (all_days <= r.d1)]
        parts.append(pd.DataFrame({"cid": cid,
                                   "date": np.repeat(days, 2),
                                   "win": np.tile(["AM", "PM"], len(days))}))
    df = pd.concat(parts, ignore_index=True).merge(raw, on=["cid", "date", "win"], how="left")
    df[["inflow", "outflow"]] = df[["inflow", "outflow"]].fillna(0).astype(int)
    df["net"] = df.inflow - df.outflow
    df = df.merge(cal[["date", "weekday"]], on="date").rename(columns={"cid": "station_id"})
    df = df[["station_id", "date", "win", "weekday", "inflow", "outflow", "net"]]
    df.to_parquet(OUT / "station_window_daily.parquet", index=False)
    print(f"station_window_daily: {len(df):,} rows, {df.station_id.nunique()} stations, "
          f"{df.date.min().date()} to {df.date.max().date()}; share of rows with net = 0: {(df.net == 0).mean():.1%}")

    # 4. station table (canonical station, with the name/coords of its canonical id)
    stations = (st[st.station_id.isin(keep)][["station_id", "name", "lat", "lon"]]
                .reset_index(drop=True))
    stations.to_parquet(OUT / "stations.parquet", index=False)

    # 5. average weekday net flow by hour of day, for example curves and the demand curve
    hourly = read_sql("""
        SELECT b.station_id, b.hour::date AS date, extract(hour FROM b.hour)::int AS hour_of_day,
               sum(b.inflow)::int AS inflow, sum(b.outflow)::int AS outflow
        FROM warehouse.station_hourly_balance b JOIN warehouse.dim_station s USING (station_id)
        WHERE s.city = 'new_york' GROUP BY 1, 2, 3""")
    hourly["date"] = pd.to_datetime(hourly["date"])
    hourly = hourly.merge(cal[["date", "weekday"]], on="date")
    hourly = hourly[hourly.weekday]
    hourly["cid"] = hourly.station_id.map(canon)
    hourly = hourly[hourly.cid.isin(keep)]
    hourly = hourly.groupby(["cid", "date", "hour_of_day"], as_index=False)[["inflow", "outflow"]].sum()
    # divide by the number of weekdays each station was active (zero-fill implied)
    n_days = df[df.weekday & (df.win == "AM")].groupby("station_id").size().rename("n_days")
    prof = hourly.groupby(["cid", "hour_of_day"])[["inflow", "outflow"]].sum().reset_index().rename(columns={"cid": "station_id"})
    prof = prof.merge(n_days, left_on="station_id", right_index=True)
    prof["avg_net"] = (prof.inflow - prof.outflow) / prof.n_days
    prof["avg_trips"] = (prof.inflow + prof.outflow) / prof.n_days
    prof[["station_id", "hour_of_day", "avg_net", "avg_trips"]].to_parquet(
        OUT / "station_hourly_profile.parquet", index=False)
    print(f"station_hourly_profile: {len(prof):,} rows")


if __name__ == "__main__":
    main()
