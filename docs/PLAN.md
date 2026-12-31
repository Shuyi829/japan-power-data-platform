# Roadmap

Assumes part-time work of roughly 8–10 hours/week. Estimates assume Claude Code
does much of the boilerplate; add 30–50% if writing everything by hand.

## Phase 1 — Data platform (≈130–190 h, ~3–4 months)

### Stage A — End-to-end MVP (≈50–70 h, 5–7 weeks)

Goal: one thin, complete pipeline before going wide.

Build order (decided 2026-10-27): **Kyushu demand + generation mix first** (step 4, Kyushu only),
then JEPX prices (step 3), then Tokyo and Kansai. Kyushu first leads straight to the
Stage A milestone, and its monthly CSV fits the bronze downloader as-is.

| # | Step | Hours | Notes |
|---|------|-------|-------|
| 1 | Repo setup | 6–8 | Review `05 weather-api-data-engineering`; dbt + DuckDB; ruff, pytest, simple CI |
| 2 | Source exploration & design | 8–12 | Download samples from every source; start quirks log; define time convention and silver schema |
| 3 | JEPX day-ahead prices | 6–10 | Check for a direct 30-min CSV before scraping HTML; backfill history |
| 4 | Generation mix — Tokyo, Kansai, Kyushu | 14–20 | cp932 encoding, header skipping, Kyushu time shift, monthly re-pulls and revision tracking |
| 5 | Weather per area | 4–6 | Reuse the weather pipeline |
| 6 | Silver models in dbt | 8–10 | Unified long tables, as-of handling, dedup by latest published version |
| 7 | Basic quality tests | 4–6 | Missing half-hours, duplicates, ranges, header validation |

Milestone: Kyushu net demand vs. floor price analysis is possible.

### Stage B — Full coverage (≈60–90 h, 6–9 weeks)

| # | Step | Hours | Notes |
|---|------|-------|-------|
| 8 | Remaining 6 TSOs | 8–12 | Config only, ideally; Chugoku extra columns, Hokuriku headers, Tohoku daily file in HTML |
| 9 | OCCTO interconnectors | 10–16 | Browser automation (Playwright), ZIP with two files, actual vs. forecast by file timestamp |
| 10 | Plant-level generation + own plant master | 14–22 | Hardest step; build master from public data; flag unknown plant codes |
| 11 | HJKS outages | 8–16 | Highest download risk: timeouts, retries; messy records |
| 12 | Orchestration in Dagster | 8–12 | Schedules, retries, backfills, schema-drift alerts |
| 13 | Freshness & quality checks | 6–8 | Per-source expected arrival times |

Simplify steps 9–11 first if running behind (e.g. one region's plants, or units above a size threshold).

### Stage C — Production polish (≈20–30 h, 2–3 weeks)

| # | Step | Hours | Notes |
|---|------|-------|-------|
| 14 | Port to Snowflake or Databricks | 10–14 | Pick the one in target job postings; check free-tier limits |
| 15 | Documentation | 6–10 | README, architecture diagram, data dictionary, quirks write-up |
| 16 | (Optional) OCCTO reserve margins | 6–10 | Day-ahead and week-ahead |

### Possible extra sources (not collected by many existing pipelines)

JEPX intraday prices, imbalance prices, futures settlements.

## Phase 2 — Market analytics marts, semantic layer and web dashboard

Each mart gets a short README explaining what it shows about the market.

- `mart_net_demand_floor` — net demand (demand − solar − wind) vs. day-ahead price per area;
  0.01 JPY/kWh floor periods; curtailment. Start with Kyushu.
- `mart_merit_order` — which units run at which price levels (Tokyo/Kansai).
- `mart_market_split` — interconnector utilization vs. area price spreads; east–west frequency converters.

### Semantic layer + web dashboard

Goal: define each business metric once, and serve every chart (and later the Phase 4 agent)
from those definitions. Same idea as a BI semantic model, built from scratch on public
data with open-source tools (no measures, names or layouts copied from any employer's model).

- **Semantic layer:** dbt semantic models + MetricFlow (`dbt-metricflow`, runs locally on
  DuckDB; the hosted Semantic Layer API needs dbt Cloud, so it is not used).
  - Entities: area, half-hour period.
  - Dimensions: area, date, hour, month, fiscal year, weekday/holiday.
  - Metrics: area price, system price, floor share (share of half hours at 0.01 JPY/kWh),
    net demand, solar/wind curtailment, market-split spread (area − system price).
- **Dashboard:** Streamlit (`dashboard/app.py`), reading `metrics.*` tables that
  `python -m jpower.metrics` materializes from the dbt saved queries. Evidence was the
  first choice, but it became Evidence Studio (account login, cloud warehouse by default),
  so Streamlit was chosen on 2026-12-30: local, no account, Python. Public link later via
  Streamlit Community Cloud, or Streamlit in Snowflake after the port.
- **First slice — done 2026-12-30:** semantic model `net_demand_floor` (17 metrics incl.
  floor share, split share, net demand at/above the floor, renewable share), 4 saved
  queries (`floor_by_month`, `floor_by_fiscal_year`, `floor_by_hour`, `floor_by_day`),
  Dagster asset `metrics/saved_queries`, and a Kyushu page: KPI row, monthly floor share,
  area vs system price, hour × fiscal-year heatmap, net demand vs price scatter.
  Next: more areas and marts as they land; host the page publicly.
- **Later:** Streamlit in Snowflake after the Stage C port; the Phase 4 text-to-SQL agent
  queries named metrics instead of writing raw joins.
- Alternative if a live semantic-layer API is needed: Cube (open source, works with DuckDB),
  at the cost of a second model outside dbt.

## Phase 3 — Forecasting and trading

- Quantile price forecast (LightGBM, walk-forward backtest, MLflow, FastAPI endpoint).
- Treat 0.01 prices as censored; consider a separate floor-probability model.
- Battery arbitrage backtest turning forecast error into P&L (no negative prices in Japan
  changes the charging economics).
- Optional: cost of demand/solar forecast error in intraday/imbalance prices.

## Phase 4 — AI layer

- Text-to-SQL agent over gold marts and the Phase 2 semantic-layer metrics, with an evaluation
  set of questions and expected answers.

## Status (2026-12-23)

**Working end to end for Kyushu:** bronze download (or `--file` for hand-downloaded files)
→ `raw.area_supply` → `silver.area_supply` (latest revision, tested) →
`gold.kyushu_demand_30min` → `data/exports/kyushu_demand_30min.csv`.
History 2023-10 onwards (earliest month at the public URL). 36 pytest + 22 dbt checks, CI green.

**Local data is not in git** (`data/` is gitignored). The bronze files are the only copy of
months that drop out of Kyushu's ~3-year window, so copy the whole `data/` folder
(bronze files + `japan_power.duckdb`, which holds the manifest) when moving machines.
On a fresh machine without it: `uv sync`, then re-run the backfill (earliest months may be gone).

**Refreshed 2026-12-23:** data now runs to 2026-12-23 10:30 JST (56,614 half hours, all `ok`),
22/22 dbt checks pass. September and October 2026 had been replaced by final 22-column files and were
re-pulled (see the SOURCES.md quirks log). The scheduler should re-pull the last ~3 months.

**JEPX spot added 2026-12-30:** FY2023–FY2026 (1 April 2023 – 30 December 2026, covering
the Kyushu history) downloaded through the JEPX form POST → `raw.spot_market` → `silver.spot_market` (area and system prices, volumes;
latest revision, tested).

**Dagster added 2026-12-30:** one job per source (`<source>_refresh`): download the re-pull
window → load raw → `dbt build` → export → metrics, plus a `dbt source freshness` check per
raw table. Schedules per source from config: Kyushu every 30 min (current month) plus a
nightly 3-month re-pull; JEPX 11:00 and 13:00 JST. They run whenever Dagster is up:
`scripts/register_dagster_task.ps1` registers a Windows logon task that starts it hidden.
Every run ends with Parquet snapshots (`data/snapshots/`) that the dashboard and the DuckDB
UI read, so readers never lock the pipeline's DuckDB file (added 2026-12-31).

**Stage A milestone reached 2026-12-30:** `gold.mart_net_demand_floor` (Kyushu net demand
vs JEPX area/system price, floor and market-split flags) and `gold.kyushu_supply_30min`
(all Kyushu metrics, one column each), both exported to CSV and rebuilt by the daily jobs.
First read: floor half hours have Kyushu net demand of about 2,800–3,900 MW on average vs
about 8,200–8,700 MW otherwise; since FY2024 about 30% of 12:00 half hours are at the floor.
72 pytest + 46 dbt checks pass.

**Next steps, in order:**
1. Publish the dashboard (Streamlit Community Cloud needs the data: ship the small
   `metrics.*` tables as files, or wait for the Snowflake port).
2. Tokyo and Kansai area supply (step 4): config entries, fixtures, tests; the mart then
   covers three areas.
3. Weather per area (step 5), reusing the weather pipeline.
4. (Optional) JEPX backfill of FY2005–FY2022; check each year's header layout.
5. Alerting (alert once, escalate, recovery message; DESIGN_REQUIREMENTS #8).
   Stage C: move off the laptop so runs don't stop when it sleeps — Dagster on a small
   EC2 instance in Tokyo (ap-northeast-1), bronze files and snapshots in S3, DuckLake or
   the Snowflake port for concurrent readers. First check that Kyushu and JEPX accept
   downloads from an AWS IP.
6. Measure the posting delays behind the schedules (Kyushu: how long after each half hour
   it appears; JEPX: when the file updates) and tune the cron minutes.

Design requirements for steps 6, 7, 12 and 13 (per-source jobs, re-pulling the previous day,
alert once then escalate, run history) are listed in `docs/DESIGN_REQUIREMENTS.md` (added 2026-12-23).

## First month checklist

- [ ] Week 1: review weather project; scaffold repo; JEPX ingestion into bronze
  - [x] Scaffold: uv + pyproject, ruff, pytest, config loader, dbt + DuckDB (area seed), CI
  - [x] Generic bronze downloader + manifest (retries, checksums, revisions kept)
  - [x] Kyushu TSO monthly CSV: fixture, config entry, generic parser with header validation
  - [x] Kyushu: real bronze download, loader into `raw.area_supply`, dbt silver (latest revision + tests), gold `kyushu_demand_30min` + CSV export
  - [x] Kyushu backfill: 2023-10 … today (earliest available at the public URL), 3 layouts handled
  - [x] JEPX: find public CSV download, save fixture, config entry, bronze ingestion (FY2026)
- [ ] Week 2: Tokyo and Kansai TSO feeds; unified silver schema
- [ ] Week 3: dbt models, tests, freshness checks; daily runs in Dagster
  - [x] Dagster: per-source daily jobs and schedules, freshness checks (2026-12-30)
- [ ] Week 4: `mart_net_demand_floor` + simple chart + first README write-up
  - [x] `mart_net_demand_floor` and `kyushu_supply_30min` (2026-12-30)
  - [x] MetricFlow metrics + Streamlit Kyushu floor-price page (2026-12-30)
