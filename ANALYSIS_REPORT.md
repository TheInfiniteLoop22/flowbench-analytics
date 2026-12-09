# FlowBench: Analysis Report

**Question.** Bike-share operators drive trucks to move bikes from full stations to empty ones. Trucks are limited, so *where should they go first?*

**Answer in one paragraph.** Bike movement in New York follows a stable commute "tide". Stations that lose bikes in the morning gain them back in the evening, and a station's pattern in autumn and winter held in summer. Because the pattern is stable, no forecasting model is needed. A standing plan that ranks stations by their imbalance on the **previous four same weekdays** captured **88%** of what a perfect-hindsight plan would in the morning (84% in the evening), against 57% (46%) for the naive rule of visiting the busiest stations. Gradient boosting and weather were tested and did not beat this simple rule, so they were left out.

All numbers are NYC Citi Bike, 30 Aug 2025 to 31 Aug 2026, weekdays, and come from the notebooks in `notebooks/`.

---

## 1. Data

| | |
|---|---|
| Source | Public Citi Bike (NYC) and Divvy (Chicago) trip files, monthly CSVs, no API key |
| Size | 51.8 million trips (45.7M NYC, 6.1M Chicago), Aug 2025 to Aug 2026 |
| One row per | one trip: start/end time, start/end station, rider type, bike type |
| Analysed here | NYC only (2,333 stations) |

**What the data does not have:** the number of bikes at a station, or its number of docks. We therefore **cannot measure stockouts** ("empty at 8:12"). An earlier experiment tried to infer inventory from a running total and was dropped because the result depended on where the running total started. This report avoids the problem by analysing **net flow**, which *is* observable and is exactly what pushes a station toward empty or full.

### How the data is prepared (the warehouse)
1. **Load.** Monthly CSVs go into a PostgreSQL staging table untouched. Row counts are checked against a manifest.
2. **Clean.** Rows with a non-positive duration and duplicate ride IDs are dropped when the trips table is built (1,058 of 51,804,679 rows). Staging is never modified, so every drop is auditable.
3. **Star schema.** A central `fact_trips` table (one row per trip) joined to dimension tables for stations (with PostGIS coordinates), dates (weekday, holiday, season) and rider type.
4. **Hourly net-flow view.** `station_hourly_balance` holds, per station per hour, arrivals, departures and their difference. This is the table the analysis reads.

**A data bug worth knowing.** The same physical station appeared under two IDs (e.g. `5980.1` and `5980.10`) because different months formatted the number differently. This split 111 stations in two and made one station look like both the biggest "bleeder" and the biggest "accumulator". It was fixed by normalising the ID and rebuilding.

---

## 2. Definitions

| Term | Meaning |
|---|---|
| **Net flow** | Bikes that arrived at a station minus bikes that left, in a time window. Negative = draining, positive = filling. |
| **Windows** | Morning rush 06:00–10:00 and evening rush 16:00–20:00. These 8 hours hold 54% of weekday departures. |
| **Weekday** | Not a weekend and not a public holiday. The main analysis uses weekdays only. |
| **Station-window-day** | The unit of analysis: one station, one window, one day (1.62 million rows). |
| **Clearly imbalanced** | A typical net flow of at least 5 bikes either way. Smaller swings are treated as noise, not a truck job. |

### Table preparation choices
- **Zero-fill.** The warehouse only has rows for hours with at least one trip. A station with no trips had a net flow of 0, so zeros are filled in between the station's first and last active day (not before it opened). 21.6% of rows are exactly 0.
- **Merged duplicate IDs.** 11 physical stations that carried two IDs (same name, within 350 m) are merged.
- **Excluded stations.** 4 non-public stations (a charging depot, labs, a shop) and 135 stations with fewer than 200 rush-window trips in the whole year.

---

## 3. Method and results

### Step 1. The pattern: a commute tide
**Method.** For every station, average its weekday net flow in the morning window and in the evening window. Label stations by the morning average: **morning drain** (≤ −3 bikes), **morning fill** (≥ +3), otherwise **balanced**. A simple rule, no model.

![Morning vs evening](reports/figures/01_am_vs_pm.png)

| Result | Value |
|---|---|
| Morning vs evening net flow, per station | **r = −0.96** |
| Morning drain / balanced / morning fill | 26% (615) / 57% (1,321) / 17% (397) of stations |
| Typical drain station | −11.5 bikes in the morning, +7.8 in the evening |
| Typical fill station | +16.9 bikes in the morning, −13.4 in the evening |
| Weekends | imbalance is about a third as large (1.9 vs 6.5 bikes), but 90% of stations lean the same way |

**Reading it.** A station that loses bikes in the morning gains them in the evening. Bikes leave residential stations on the way to work and return on the way home. Fill stations cluster in Midtown and lower Manhattan; drain stations surround them.

![Station types](reports/figures/01_type_map.png)

### Step 2. Stability: does the pattern hold?
**Method.** Compare each station with itself across two periods: **early** (1 Sep 2025 to 31 May 2026, nine months) and **late** (1 Jul to 31 Aug 2026, summer). June is left out as a gap. 2,235 stations are active in both. Measures: correlation of each station's average between periods, whether its label is unchanged, whether clearly imbalanced stations keep their direction, and overlap of the top 50.

![Stability](reports/figures/02_stability_scatter.png)

| Result | Value |
|---|---|
| Station vs itself, early vs late (morning, evening) | **r = 0.97, 0.97** |
| Same label in both periods | 89% (drain 94%, balanced 87%, fill 90%) |
| Clearly imbalanced stations keeping their direction | **99.2%** (731 stations) |
| Top-50 most imbalanced stations in common | 74% (37 of 50) |
| On a single morning, clear stations move the expected way / by ≥ 5 bikes | 93% / 82% |

**Reading it.** The imbalance is **structural**, not random day-to-day noise. That justifies planning from history. Single mornings still vary in size, so the plan is judged by how much real imbalance it captures, not by predicting every station exactly.

### Step 3. Size: how big is the problem?
**Method.** Rank stations by typical weekday morning imbalance (average absolute net flow) and see how concentrated it is. Then count, for each weekday, the stations clearly short of bikes (≤ −5) or piling up (≥ +5).

![Concentration](reports/figures/03_concentration.png)

| Result | Value |
|---|---|
| Top 10% of stations (233) hold | **46%** of morning imbalance |
| Top 50 stations hold | 16% |
| Stations holding half of it | 272 (12%) |
| Typical weekday morning | 532 stations clearly short of bikes (about 7,700 bikes; roughly 385 truck loads of 20) and 338 piling up (about 7,200 bikes) |
| Typical weekday evening | 315 short, 413 piling up |

**Reading it.** The problem is concentrated enough for a shortlist to make sense, but wide: it is not solved by looking after a handful of hotspots. It is far larger than one truck, so *where to go first* matters.

### Step 4. Action: a standing plan, tested on days it had not seen
**The plan (a rule, not a model).** For each weekday and window, rank stations by the average absolute net flow of the same station and window on the **previous four same weekdays**. The top K (default 50) is the shortlist. Each station is marked *needs bikes* (negative) or *needs pickup* (positive). "Next Tuesday looks like the last four Tuesdays."

**Backtest.** Every weekday from 13 Oct 2025 to 31 Aug 2026 (222 mornings). Each day's plan uses **only earlier days** (a unit test confirms nothing from the future leaks in). Plans are compared on:
- **Imbalance captured:** real |net flow| summed over the plan's 50 stations ÷ the same sum for the 50 stations that *actually* had the biggest imbalance that day (perfect hindsight = 100%).
- **Hit rate:** how many of the real top 50 the plan found.

| Plan | Idea | Captured AM | Captured PM | Hit rate AM | Hit rate PM |
|---|---|---|---|---|---|
| Busiest stations | visit the stations with the most trips (naive rule) | 57% | 46% | 29% | 22% |
| Long-run average | rank by everything seen so far | 83% | 80% | 62% | 58% |
| **Last 4 same weekdays** | **the proposed plan** | **88%** | **84%** | **67%** | **62%** |
| Perfect hindsight | the true top 50 | 100% | 100% | 100% | 100% |

![By month](reports/figures/03_plan_by_month.png)

- **Holds all year.** The worst month for the proposed plan was December 2025 (79%); spring and summer reached 90% or more.
- **Shortlist size barely matters.** Morning capture is 88% at K = 20, 88% at 50, 89% at 100 and 90% at 200. The busiest-stations rule needs far more visits to catch up (45%, 57%, 59%, 70%). A small team gets most of the benefit.
- **Why four weeks?** Recent weeks adapt to seasonal change faster than a long-run average.

**Pairing.** For one day's shortlist, each station that needs bikes is matched with the nearest station that has spare bikes (within 1.5 km, at most 20 bikes per move). This is **simple greedy matching, not optimal truck routing**.

| Result | Value |
|---|---|
| Median haul across all 222 backtest mornings | 0.94 km |
| Share of short stations matched with a nearby source on a typical day | 71% |
| Every clear drain station (466) to the nearest clear fill station | median 0.65 km, 90% within 1.13 km |

**Reading it.** Spare bikes are usually a short drive away, so rebalancing can use short hauls.

---

## 4. What was tested and dropped

Before settling on the standing plan, a machine-learning approach was tried: predict each station's rush-window net flow with gradient boosting using calendar, weather, location and history features. Test: the last two months held out (July–August 2026), NYC, rush windows.

| Model | Error (bikes) | Top-50 hit rate | Imbalance captured |
|---|---|---|---|
| Whole-year "typical day" average | 4.16 | 54.6% | 79.3% |
| Average of the last 4 same weekdays (no ML) | 3.85 | 58.5% | 81.1% |
| Gradient boosting, calendar + history | 3.76 | 58.2% | 80.9% |
| Gradient boosting, + weather | 3.73 | 58.2% | 80.9% |

- Nearly all of the gain over the typical-day baseline came from simply using **recent weeks**. Boosting added about 2% less error and **no** better shortlist.
- **Weather added about 0.03 bikes of accuracy.** Rain lowers arrivals *and* departures at a station together, so their difference (net flow) barely moves. Weather changes how *busy* a station is, not which way it leans.
- **Decision:** a rule anyone can state beats a model nobody needs. This test is kept in `notebooks/00_feasibility.ipynb`. (Its numbers include weekends and a slightly different evaluation than Step 4, so its captured figures differ from the table above.)

---

## 5. Limitations

- **No inventory data.** The analysis is about *net flow*, which causes stockouts. It does not measure them. Live availability feeds (GBFS) would be needed to validate against real empty and full stations.
- **One year of data.** Each season has been seen once. The stability test (autumn–spring vs summer) is encouraging but not proof across years.
- **Weekdays only.** Weekends lean the same way but are about a third the size and are not planned here.
- **Greedy pairing.** It shows that nearby supply exists. It is not an optimal vehicle-routing solution and ignores traffic, truck routes and timing.
- **Net flow is partly random day to day.** No plan reaches 100%. The perfect-hindsight benchmark makes that visible.
- **NYC only.** The same pipeline could be run on Chicago; this was left out to keep the story focused.

---

## 6. Reproduce it

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows; use .venv/bin on Linux/macOS

# warehouse (about 2 hours for the full 51.8M rows; skip if you only want to run the app)
docker compose up -d
cp .env.example .env
pip install -r etl/requirements.txt
python etl/run_migrations.py
python etl/download_and_load.py --city new_york --start 202509 --end 202608
python etl/download_and_load.py --city chicago  --start 202509 --end 202608
python etl/build_warehouse.py
python etl/warehouse_checks.py

# analysis tables and plan results (reads the warehouse, writes data/exports/)
python -m src.build_table
python -m src.plan

# notebooks, tests, app
jupyter notebook notebooks/
python -m pytest tests -q
streamlit run app/streamlit_app.py       # needs only data/exports/, no database
```

### Where things are

| Path | What it holds |
|---|---|
| `etl/` | Download, load, data-quality checks, warehouse build |
| `warehouse/` | SQL migrations (staging, star schema, hourly net-flow view) and transforms |
| `src/build_table.py` | Builds the zero-filled station-window-day table from the warehouse |
| `src/analysis.py` | Station means, drain/fill/balanced labels |
| `src/plan.py` | The standing plan, the leak-free backtest, greedy pairing |
| `notebooks/` | `01_pattern`, `02_stability`, `03_size_and_plan` (the narrative) and `00_feasibility` (the ML test) |
| `app/streamlit_app.py` | Three pages: the pattern, dispatch plan, how good is the plan |
| `data/exports/` | Small parquet files the notebooks and app read |
| `reports/figures/` | Charts used in this report |
| `tests/` | The no-leakage test |
