# Japan Power Data Platform

Half-hourly data platform for the Japanese wholesale power market, built only from
**public** sources (JEPX, the 9 regional TSOs, OCCTO, HJKS) and open weather data.

- Roadmap: [docs/PLAN.md](docs/PLAN.md)
- Sources and quirks: [docs/SOURCES.md](docs/SOURCES.md)

## Workflow

![Pipeline workflow: public sources through bronze, raw, silver, gold and metrics to the dashboard](docs/workflow.svg)

Edit [docs/workflow.drawio](docs/workflow.drawio) in draw.io, then re-export it as `docs/workflow.svg`.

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

## Reading the data without blocking the pipeline

DuckDB lets one process write a database file only while no other process has it open,
so readers never open `data/japan_power.duckdb`. Every pipeline run ends by exporting
`ref`, `silver`, `gold` and `metrics` as Parquet snapshots in `data/snapshots/`
(`<schema>/<table>.parquet`, swapped in whole). The dashboard and the DuckDB UI read
those, under the same table names (`gold.mart_net_demand_floor`, ...):

```powershell
uv run python -m jpower.snapshots --ui     # DuckDB UI on the snapshots; Ctrl+C to stop
uv run python -m jpower.snapshots          # refresh the snapshots by hand
```

Snapshots are at most one run old (about 30 minutes). Opening the warehouse file itself
(e.g. `duckdb.connect('data/japan_power.duckdb')`) still blocks the scheduled runs.

## Scheduled runs (Dagster)

One job per source (`<source>_refresh`): download the files in the run's re-pull window →
load raw → `dbt build` (models + tests) → CSV exports → MetricFlow `metrics.*` tables,
plus a `dbt source freshness` check per raw table. Schedules live in `config/sources.yaml`
(cron in JST); each passes its own re-pull window.

| Schedule | When (JST) | Re-pulls |
|---|---|---|
| `kyushu_area_supply_every_30min` | :10 and :40 every hour | current month (and the previous one on the 1st) — 1 request |
| `kyushu_area_supply_nightly_3_months` | 01:25 | current month + 3 before, so final files replace preliminary ones — 4 requests |
| `jepx_spot_daily` | 11:00 | fiscal-year file(s) covering yesterday … tomorrow |
| `jepx_spot_daily_retry` | 13:00 | same, in case 11:00 was before the file updated |

**Run it automatically (Windows):** register a scheduled task once; it starts Dagster
(UI + scheduler) hidden at every logon and restarts it if it crashes:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_dagster_task.ps1
```

Remove it with `Unregister-ScheduledTask -TaskName "jpower-dagster" -Confirm:$false`.
To load new code, restart it. `Stop-ScheduledTask` only ends the wrapper script, so also
end the old `dagster.exe` tree before starting it again:

```powershell
Stop-ScheduledTask -TaskName "jpower-dagster"
Get-Process dagster -ErrorAction SilentlyContinue | ForEach-Object { taskkill /PID $_.Id /T /F }
Start-ScheduledTask -TaskName "jpower-dagster"
```

Without the task, start it by hand with `powershell -ExecutionPolicy Bypass -File scripts\run_dagster.ps1`.
UI: http://127.0.0.1:3000; logs: `.dagster_home/logs/`. Schedules start as RUNNING;
pause one in the UI under Automation.

Runs only happen while the computer is on and awake; after a gap, the next run's
re-pull window catches up. Runs are queued one at a time. **Any other process that has
`data/japan_power.duckdb` open makes them fail**: browse the Parquet snapshots instead
(below). One run without the scheduler:

```powershell
$env:DAGSTER_HOME = "$PWD\.dagster_home"
uv run dagster job execute -m jpower.orchestration.definitions -j jepx_spot_refresh
```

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
                      metrics.py (MetricFlow saved queries -> metrics.* tables),
                      snapshots.py (Parquet read copies in data/snapshots/)
dashboard/            Streamlit app (Kyushu floor-price page)
dbt/jpower/           dbt project: seeds (area codes), silver and gold models
tests/                pytest tests; tests/fixtures/ holds one raw sample file per source
data/                 local DuckDB + bronze files (gitignored)
```
