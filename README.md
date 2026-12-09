# FlowBench

**Where should a bike-share operator send trucks first?**

Bike-share stations drift out of balance: some run out of bikes, others run out of free docks. Operators fix this by driving trucks between stations, and trucks are limited. This project uses 51.8 million Citi Bike and Divvy trips to find out where and when the imbalance happens, how stable it is, and how much of it a simple plan can cover.

The analysis is on **NYC Citi Bike weekdays, Aug 2025 to Aug 2026** (2,333 stations). Full method and results: [ANALYSIS_REPORT.md](ANALYSIS_REPORT.md).

## Findings

| | Result |
|---|---|
| **A commute tide** | A station's morning and evening net flow mirror each other (r = −0.96). 26% of stations lose bikes in the morning and refill in the evening, 17% do the reverse, 57% stay balanced. |
| **It is stable** | Compared with themselves, autumn–spring vs summer, stations keep their pattern (r = 0.97). 99% of clearly imbalanced stations kept their direction. |
| **It is big, and concentrated** | The top 10% of stations hold 46% of the imbalance. A typical weekday morning has about 530 stations clearly short of bikes. |
| **A simple plan works** | Ranking stations by the previous four same weekdays captures **88%** of a perfect-hindsight plan's morning imbalance (84% evening), versus 57% (46%) for visiting the busiest stations. |
| **Supply is nearby** | A station short of bikes has a station with spare bikes a median 0.65 km away. |
| **No model needed** | Gradient boosting and weather were tested. They did not beat the four-week rule, so they were left out (see the report, section 4). |

![Station types across NYC](reports/figures/01_type_map.png)

**What is not claimed.** The source data has no bike or dock counts, so stockouts cannot be measured. The analysis is about *net flow* (bikes arriving minus bikes leaving), which is what pushes a station toward empty or full.

## How it works

```
Citi Bike / Divvy CSVs (public, no key)
        |  etl/download_and_load.py
        v
PostgreSQL staging table (never modified)
        |  warehouse/ migrations + transforms (plain, versioned SQL)
        v
star schema: fact_trips, dim_station (PostGIS), dim_time, dim_user_type
        |  warehouse.station_hourly_balance (arrivals, departures, net per station-hour)
        v
src/build_table.py   zero-filled station x day x rush-window table  ->  data/exports/
        v
notebooks/           01 pattern  02 stability  03 size and plan
src/plan.py          standing plan, leak-free backtest, nearby-station pairing
        v
app/streamlit_app.py three pages, reads only data/exports/
```

**Stack:** PostgreSQL + PostGIS, Python (pandas, scikit-learn for one distance lookup), Streamlit, Docker Compose.

### Data engineering notes
- **Scale and cleaning:** 51,804,679 staged rows; 1,058 dropped at load time (non-positive durations and duplicate ride IDs). Staging is never modified, so every drop is auditable.
- **A bug worth telling:** net-flow analysis showed one physical station as both the biggest "bleeder" and the biggest "accumulator". Different months formatted the same numeric `station_id` differently (`5980.1` vs `5980.10`), splitting 111 stations in two. Fixed with `warehouse.normalize_station_id()` and a full rebuild.
- **Zero-fill:** the warehouse only stores hours with at least one trip. For the analysis, missing hours are filled with zero net flow between each station's first and last active day.
- **Duplicate IDs in NYC:** 11 stations that were re-issued an ID mid-year are merged by name and location; 4 non-public stations (depots, labs) are excluded.

## The app

Three pages: **The pattern** (station map and types), **Dispatch plan** (pick a day and see the shortlist, suggested moves and what actually happened), **How good is the plan?** (comparison, by month, shortlist size).

```bash
pip install -r requirements.txt
streamlit run app/streamlit_app.py       # needs only data/exports/, no database
```

## Run the analysis

```bash
docker compose up -d                      # Postgres + PostGIS on :5433
cp .env.example .env
pip install -r etl/requirements.txt

python etl/run_migrations.py
python etl/download_and_load.py --city new_york --start 202509 --end 202608
python etl/download_and_load.py --city chicago  --start 202509 --end 202608
python etl/build_warehouse.py             # about 1-2 hours for the full 51.8M rows
python etl/warehouse_checks.py

python -m src.build_table                 # analysis tables -> data/exports/
python -m src.plan                        # plan backtest and app exports
python -m pytest tests -q                 # the plan only uses earlier days
jupyter notebook notebooks/
```

## Known limitations

- No inventory or dock counts, so this predicts pressure, not measured stockouts. Live availability data (GBFS) would be needed to validate it.
- One year of data: each season is seen once.
- Weekdays only; weekends lean the same way but are about a third the size.
- Pairing is simple greedy matching, not optimal truck routing.
- The full warehouse rebuild takes 1-2 hours (batch job, not optimized).

## Repo layout

```
etl/          download, load, data-quality checks, warehouse build
warehouse/    SQL migrations and transforms (star schema, hourly net-flow view)
src/          build_table.py, analysis.py, plan.py
notebooks/    01_pattern, 02_stability, 03_size_and_plan, 00_feasibility
app/          Streamlit app
data/exports/ small parquet files the notebooks and app read
reports/      figures used in the report
tests/        no-leakage test
```
