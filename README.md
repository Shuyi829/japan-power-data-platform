# Japan Power Data Platform

Half-hourly data platform for the Japanese wholesale power market, built only from
**public** sources (JEPX, the 9 regional TSOs, OCCTO, HJKS) and open weather data.

- Roadmap: [docs/PLAN.md](docs/PLAN.md)
- Sources and quirks: [docs/SOURCES.md](docs/SOURCES.md)

## Setup

```bash
uv sync                      # Python 3.11 env + dependencies
cp .env.example .env         # fill in only if you use Snowflake
uv run ruff check .
uv run pytest
cd dbt/jpower && uv run dbt build --profiles-dir .
```

## Dashboard and semantic layer

Metrics (floor share, area and system price, net demand, renewable share, ...) are defined
once in dbt semantic models (MetricFlow, `dbt/jpower/models/semantic/_semantic.yml`).
Each dbt saved query is materialized as a `metrics.<name>` table, and the Streamlit
dashboard reads those tables.

```powershell
uv run python -m jpower.metrics                # metrics.floor_by_month, _by_fiscal_year, _by_hour, _by_day
uv run streamlit run dashboard/app.py          # http://localhost:8501
cd dbt/jpower; uv run mf query --saved-query floor_by_fiscal_year   # ad hoc, via MetricFlow
```

The dashboard opens the database read-only; stop it before a manual `dbt build` if
DuckDB reports the file as locked.

## Daily runs (Dagster)

One job per source, each on its own schedule (cron in JST, from `config/sources.yaml`):
download the source's re-pull window → load raw → `dbt build` (models + tests) → export,
plus a `dbt source freshness` check per raw table.

| Job | Schedule (JST) | Re-pulls each run |
|---|---|---|
| `kyushu_area_supply_daily` | 01:30 | current month + 3 before (final files replace preliminary ones) |
| `jepx_spot_daily` | 11:00 | fiscal-year file(s) covering yesterday … tomorrow |

```powershell
$env:DAGSTER_HOME = "$PWD\.dagster_home"   # queue allows one run at a time (DuckDB)
uv run dagster dev                         # UI at http://localhost:3000; switch schedules on there
uv run dagster job execute -m jpower.orchestration.definitions -j jepx_spot_daily  # one run, no UI
```

Schedules start switched off. They only fire while `dagster dev` (or a daemon) is running.

## Pipeline by hand (Kyushu area supply)

```bash
# 1. Bronze: download the month (or store a file you downloaded by hand)
uv run python -m jpower.ingest.bronze --source kyushu_area_supply --date 2026-10-01
uv run python -m jpower.ingest.bronze --source kyushu_area_supply --date 2026-10-01 --file <path>

# 2. Raw: parse every new bronze file into raw.area_supply
uv run python -m jpower.load --source kyushu_area_supply

# 3. Silver + gold + tests
cd dbt/jpower && uv run dbt build --profiles-dir . && cd ../..

# 4. CSV: data/exports/<table>.csv
uv run python -m jpower.export --table gold.kyushu_demand_30min
uv run python -m jpower.export --table gold.kyushu_supply_30min
uv run python -m jpower.export --table gold.mart_net_demand_floor
```

| Layer | Table | What it holds |
|---|---|---|
| bronze | files + `bronze.manifest` | raw files unchanged; one manifest row per attempt (new / unchanged / error) |
| raw | `raw.area_supply`, `raw.spot_market` | parsed rows of **every** file version, with `downloaded_at_utc` |
| silver | `silver.area_supply` | latest revision per area, half hour, metric; tested for duplicates, gaps, plausibility, Kyushu balance |
| silver | `silver.spot_market` | JEPX day-ahead area and system prices, bid and contract volumes; tested for duplicates, gaps, price floor, contracts within bids |
| gold | `gold.kyushu_demand_30min` | `period_start_jst, period_end_jst, date, time, demand_mw, quality_flag` |
| gold | `gold.kyushu_supply_30min` | Kyushu demand, every fuel, storage, interconnector and curtailment, one MW column each |
| gold | `gold.mart_net_demand_floor` | net demand (demand − solar − wind) vs JEPX area and system price; floor (0.01) and market-split flags |
| metrics | `metrics.floor_by_*` | MetricFlow saved queries (month, fiscal year, hour of day, day) used by the dashboard |

Identical re-downloads are not stored twice; revised files are kept side by side, and
silver picks the most recent download, so earlier views can always be rebuilt from raw.

## Layout

```
config/sources.yaml   per-source reader config (URL template, encoding, headers, time convention)
src/jpower/           Python package: config, bronze ingestion, readers, loader, export,
                      orchestration/ (Dagster jobs, schedules, freshness checks),
                      metrics.py (MetricFlow saved queries -> metrics.* tables)
dashboard/            Streamlit app (Kyushu floor-price page)
dbt/jpower/           dbt project: seeds (area codes), silver and gold models
tests/                pytest tests; tests/fixtures/ holds one raw sample file per source
data/                 local DuckDB + bronze files (gitignored)
```
