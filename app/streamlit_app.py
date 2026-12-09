"""FlowBench: bike-share rebalancing analysis (Streamlit app).

Run:  streamlit run app/streamlit_app.py
Reads only the small files in data/exports/. No database is needed.
"""
import json
import pathlib
import sys

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.analysis import EXPORTS, TYPE_COLORS, TYPE_ORDER      # noqa: E402
from src.plan import PLAN_NAMES, pair_stations                 # noqa: E402

PROPOSED = "Last 4 same weekdays"
WIN_LABEL = {"AM": "Morning rush (06:00-10:00)", "PM": "Evening rush (16:00-20:00)"}

st.set_page_config(page_title="FlowBench", layout="wide")


@st.cache_data
def load_data():
    return {
        "summary": pd.read_parquet(EXPORTS / "station_summary.parquet"),
        "profile": pd.read_parquet(EXPORTS / "station_hourly_profile.parquet"),
        "top": pd.read_parquet(EXPORTS / "dispatch_top100.parquet"),
        "bt": pd.read_parquet(EXPORTS / "plan_backtest.parquet"),
        "stations": pd.read_parquet(EXPORTS / "stations.parquet"),
        "k": json.loads((EXPORTS / "summary.json").read_text())["k_sensitivity_am"],
    }


# ---------------------------------------------------------------- page 1
def page_pattern():
    d = load_data()
    s = d["summary"]
    st.title("The pattern: a commute tide")
    st.markdown(
        "**Net flow** = bikes that arrived at a station minus bikes that left, in a time window. "
        "Negative means the station is draining (it will run out of bikes). Positive means it is "
        "filling up (it will run out of docks). Everything here is NYC Citi Bike on **weekdays**, "
        "Aug 2025 to Aug 2026."
    )
    counts = s["type"].value_counts()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Stations analysed", f"{len(s):,}")
    for col, t in zip((c2, c3, c4), TYPE_ORDER):
        col.metric(t, f"{counts.get(t, 0) / len(s):.0%}", f"{counts.get(t, 0)} stations", delta_color="off")

    left, right = st.columns(2)
    with left:
        st.subheader("Where the types are")
        st.map(s, latitude="lat", longitude="lon", color="color", size=40)
        st.caption("Orange = loses bikes in the morning (residential). Blue = gains bikes "
                   "(Midtown and lower Manhattan, transit hubs). Grey = balanced.")
    with right:
        st.subheader("Morning vs evening")
        fig, ax = plt.subplots(figsize=(5, 4.4))
        for t in TYPE_ORDER:
            g = s[s["type"] == t]
            ax.scatter(g.am_net, g.pm_net, s=6, alpha=.55, color=TYPE_COLORS[t], label=t)
        ax.axhline(0, color="k", lw=.5)
        ax.axvline(0, color="k", lw=.5)
        ax.set_xlabel("average morning net flow (bikes)")
        ax.set_ylabel("average evening net flow (bikes)")
        ax.legend(frameon=False)
        ax.spines[["top", "right"]].set_visible(False)
        st.pyplot(fig)
        st.caption(f"Stations mirror themselves: r = {s.am_net.corr(s.pm_net):.2f}. "
                   "A station that loses bikes in the morning gains them in the evening.")

    st.subheader("Look at one station")
    ranked = s.assign(size=s.am_net.abs()).sort_values("size", ascending=False)
    options = ranked.station_id.tolist()
    names = s.set_index("station_id").name
    pick = st.selectbox("Station (largest morning imbalance first)", options,
                        format_func=lambda i: f"{names[i]}  ({s.set_index('station_id').type[i]})")
    prof = d["profile"][d["profile"].station_id == pick].set_index("hour_of_day").avg_net
    prof = prof.reindex(range(24), fill_value=0).rename("average net flow (bikes per hour)")
    st.bar_chart(prof)
    st.caption("Average weekday net flow by hour of day. Below zero = losing bikes.")


# ---------------------------------------------------------------- page 2
def page_dispatch():
    d = load_data()
    top, bt, stations = d["top"], d["bt"], d["stations"].set_index("station_id")
    st.title("Dispatch plan")
    st.markdown(
        "The plan is a simple rule: **rank stations by their average imbalance on the previous four "
        "same weekdays**, and visit the top ones. Pick a past day to see the plan and what "
        "actually happened."
    )
    dates = sorted(top.date.unique())
    c1, c2, c3, c4 = st.columns(4)
    day = c1.date_input("Date (weekday)", value=pd.Timestamp(dates[-1]).date(),
                        min_value=pd.Timestamp(dates[0]).date(), max_value=pd.Timestamp(dates[-1]).date())
    win = c2.radio("Window", ["AM", "PM"], format_func=lambda w: WIN_LABEL[w], horizontal=False)
    k = c3.slider("Stations to visit (K)", 10, 100, 50, step=10)
    cap = c4.slider("Truck capacity (bikes)", 10, 40, 20, step=5)

    day_ts = pd.Timestamp(day)
    sel = top[(top.date == day_ts) & (top.win == win)].sort_values("rank").head(k)
    if sel.empty:
        st.warning("No plan for that day: it is a weekend or holiday, or too early in the data to "
                   "have four earlier same weekdays.")
        return

    st.metric("Plan quality that day (top 50 vs perfect hindsight)",
              _captured(bt, day_ts, win), help="Real imbalance at the plan's 50 stations divided by "
              "the imbalance at the 50 stations that really had the most.")

    sel = sel.assign(
        station=sel.station_id.map(stations.name),
        action=sel.predicted_net.map(lambda x: "needs bikes" if x < 0 else "needs pickup"),
    )
    st.subheader("Shortlist")
    st.dataframe(
        sel[["rank", "station", "action", "predicted_net", "actual_net"]].rename(columns={
            "predicted_net": "plan: expected net flow", "actual_net": "what actually happened"}),
        hide_index=True, width="stretch",
        column_config={"plan: expected net flow": st.column_config.NumberColumn(format="%.1f"),
                       "what actually happened": st.column_config.NumberColumn(format="%d")})

    st.subheader("Suggested moves")
    shortlist = sel.set_index("station_id").predicted_net
    moves = pair_stations(shortlist, stations[["lat", "lon"]], capacity=cap)
    if moves.empty:
        st.info("No nearby pairs within 1.5 km for this shortlist.")
    else:
        moves["from (has spare bikes)"] = moves.from_station.map(stations.name)
        moves["to (needs bikes)"] = moves.to_station.map(stations.name)
        st.dataframe(moves[["from (has spare bikes)", "to (needs bikes)", "bikes", "km"]],
                     hide_index=True, width="stretch")
        st.caption(f"{len(moves)} truck loads, {moves.bikes.sum()} bikes, median haul "
                   f"{moves.km.median():.2f} km. Simple greedy matching of each short station with the "
                   "nearest station that has spare bikes (within 1.5 km). It is not optimal truck routing.")


def _captured(bt, day, win):
    r = bt[(bt.date == day) & (bt.win == win) & (bt.plan == PROPOSED)]
    return f"{r.captured.iloc[0]:.0%}" if len(r) else "n/a"


# ---------------------------------------------------------------- page 3
def page_quality():
    d = load_data()
    bt = d["bt"]
    st.title("How good is the plan?")
    st.markdown(
        "Every weekday from mid-October 2025 to August 2026, each plan picks 50 stations **using only "
        "earlier days**. **Imbalance captured** = real imbalance at the plan's 50 stations divided by "
        "the same figure for the 50 stations that *really* had the most that day (perfect hindsight = 100%). "
        "**Hit rate** = how many of the real top 50 the plan found."
    )
    desc = {"Busiest stations": "Visit the stations with the most trips (naive rule)",
            "Long-run average": "Rank by the average imbalance over everything seen so far",
            PROPOSED: "Rank by the previous four same weekdays (the proposed plan)"}
    m = bt.groupby(["plan", "win"])[["captured", "hit_rate"]].mean().unstack("win")
    rows = []
    for p in PLAN_NAMES:
        rows.append({"Plan": p, "Idea": desc[p],
                     "Captured, morning": m.loc[p, ("captured", "AM")], "Captured, evening": m.loc[p, ("captured", "PM")],
                     "Hit rate, morning": m.loc[p, ("hit_rate", "AM")], "Hit rate, evening": m.loc[p, ("hit_rate", "PM")]})
    rows.append({"Plan": "Perfect hindsight", "Idea": "The 50 stations that really had the biggest imbalance",
                 "Captured, morning": 1.0, "Captured, evening": 1.0, "Hit rate, morning": 1.0, "Hit rate, evening": 1.0})
    pct = {c: st.column_config.NumberColumn(format="percent") for c in
           ["Captured, morning", "Captured, evening", "Hit rate, morning", "Hit rate, evening"]}
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config=pct)

    st.subheader("Does it hold all year?")
    win = st.radio("Window", ["AM", "PM"], format_func=lambda w: WIN_LABEL[w], horizontal=True)
    by_month = (bt[bt.win == win].assign(month=lambda x: x.date.dt.to_period("M").astype(str))
                .pivot_table(index="month", columns="plan", values="captured")[PLAN_NAMES])
    st.line_chart(by_month, y_label="share of imbalance captured")
    st.caption(f"Worst month for the proposed plan: {by_month[PROPOSED].idxmin()} "
               f"({by_month[PROPOSED].min():.0%}).")

    st.subheader("How many stations can the operator visit?")
    k = pd.DataFrame(d["k"]).T[PLAN_NAMES]
    k.index.name = "stations visited (K)"
    st.dataframe(k.map(lambda v: f"{v:.0%}"), width="stretch")
    st.caption("Morning window. The proposed plan is already strong with a short list, so a small "
               "team gets most of the benefit.")

    st.subheader("What this does not show")
    st.markdown(
        "- The data has no bike or dock counts, so this is about **net flow**, not measured stockouts.\n"
        "- One year of data. Seasons have each been seen once.\n"
        "- Pairing is simple greedy matching, not optimal routing."
    )


pages = [
    st.Page(page_pattern, title="The pattern", icon=":material/map:", url_path="pattern", default=True),
    st.Page(page_dispatch, title="Dispatch plan", icon=":material/local_shipping:", url_path="dispatch"),
    st.Page(page_quality, title="How good is the plan?", icon=":material/fact_check:", url_path="quality"),
]
st.navigation(pages).run()
