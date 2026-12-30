"""Dagster definitions: one daily job per source, built from config/sources.yaml.

Asset graph (keys in brackets):

    bronze/<source>  ->  raw/<domain>  ->  silver/<domain>  ->  gold/<mart>  ->  exports/<mart>
    (download)           (load.py)         (dbt models, as dagster-dbt assets)   (export.py)

- One bronze asset per source, so one publisher's outage fails only its own asset, with
  its own retry policy (exponential backoff, capped). Each run re-pulls the source's
  configured window of files (``repull_days_back`` / ``repull_days_ahead``), so revisions
  and anything a missed run left behind are picked up; unchanged files are not stored twice.
- One raw asset per domain table; it loads every pending bronze file of that domain.
- dbt models and tests run as assets and asset checks via dagster-dbt.
- Each raw asset has a freshness check that runs ``dbt source freshness`` for its table
  (thresholds live in dbt/jpower/models/silver/_sources.yml).
- Runs execute in one process and the instance queue allows one run at a time
  (.dagster_home/dagster.yaml), because DuckDB allows a single writer.

Run locally:

    $env:DAGSTER_HOME = "$PWD\\.dagster_home"; uv run dagster dev
"""

import datetime as dt
import json
import time
from collections.abc import Mapping
from typing import Any

import dagster as dg
import duckdb
from dagster_dbt import DagsterDbtTranslator, DbtCliResource, DbtProject, dbt_assets

from jpower.config import PROJECT_ROOT, SourceConfig, load_sources
from jpower.export import DEFAULT_EXPORT_DIR, export_table
from jpower.ingest.bronze import DEFAULT_DB, download, make_session, period_key, periods_between
from jpower.load import load_source
from jpower.metrics import compile_sql, materialize, saved_query_names

JST = dt.timezone(dt.timedelta(hours=9), "JST")
DBT_DIR = PROJECT_ROOT / "dbt" / "jpower"
EXPORTS = [  # gold tables written to data/exports/ as CSV
    "gold.kyushu_demand_30min",
    "gold.kyushu_supply_30min",
    "gold.mart_net_demand_floor",
]

SOURCES = load_sources()
DOMAINS = sorted({s.domain for s in SOURCES.values()})

dbt_project = DbtProject(project_dir=DBT_DIR, profiles_dir=DBT_DIR)
dbt_project.prepare_if_dev()  # `dagster dev` re-parses the dbt project on start
if not dbt_project.manifest_path.exists():  # e.g. a fresh clone or CI before any dbt run
    dbt_project.preparer.prepare(dbt_project)


# --- bronze: one asset per source ---------------------------------------------------------


def repull_days(source: SourceConfig, today: dt.date) -> list[dt.date]:
    """One date per file period in the source's re-pull window around ``today`` (JST)."""
    start = today - dt.timedelta(days=source.repull_days_back)
    end = today + dt.timedelta(days=source.repull_days_ahead)
    return periods_between(source, start, end)


def _bronze_asset(source: SourceConfig) -> dg.AssetsDefinition:
    @dg.asset(
        name=source.name,
        key_prefix="bronze",
        group_name="bronze",
        description=f"Raw {source.name} files, re-pulled for the configured window.",
        retry_policy=dg.RetryPolicy(
            max_retries=3, delay=300, backoff=dg.Backoff.EXPONENTIAL
        ),  # 5, 10, 20 min: rides out short outages without hammering the site
        kinds={"python", "duckdb"},
    )
    def _asset(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
        today = dt.datetime.now(JST).date()
        statuses: dict[str, str] = {}
        failures: list[str] = []
        session = make_session()
        with duckdb.connect(str(DEFAULT_DB)) as con:
            for i, day in enumerate(repull_days(source, today)):
                if i:
                    time.sleep(1.0)  # one request per second, as in the CLI backfill
                key = period_key(source, day)
                try:
                    row = download(source, day, con=con, session=session)
                    statuses[key] = row.status
                    context.log.info(f"{key}: {row.status} ({row.bytes} bytes)")
                except Exception as exc:  # try every period, then fail with all errors
                    statuses[key] = "error"
                    failures.append(f"{key}: {exc}")
        if failures:
            raise dg.Failure(
                description=f"{source.name}: {len(failures)} download(s) failed",
                metadata={"errors": "\n".join(failures)},
            )
        return dg.MaterializeResult(
            metadata={
                "periods": ", ".join(statuses),
                "new_files": sum(s == "new" for s in statuses.values()),
            }
        )

    return _asset


# --- raw: one asset per domain table --------------------------------------------------------


def _raw_asset(domain: str) -> dg.AssetsDefinition:
    sources = [s for s in SOURCES.values() if s.domain == domain]

    @dg.asset(
        name=domain,
        key_prefix="raw",
        group_name="raw",
        deps=[dg.AssetKey(["bronze", s.name]) for s in sources],
        description=f"raw.{domain}: parsed rows of every stored file version.",
        kinds={"python", "duckdb"},
    )
    def _asset(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
        rows = 0
        files = 0
        with duckdb.connect(str(DEFAULT_DB)) as con:
            for source in sources:
                loaded = load_source(con, source)
                files += len(loaded)
                rows += sum(loaded.values())
                context.log.info(f"{source.name}: {len(loaded)} file(s), {rows} rows")
            total = con.execute(f"select count(*) from raw.{domain}").fetchone()[0]
        return dg.MaterializeResult(
            metadata={"files_loaded": files, "rows_loaded": rows, "table_rows": total}
        )

    return _asset


def freshness_status(sources_json: Mapping[str, Any], domain: str) -> tuple[str, str]:
    """(status, detail) of raw.<domain> from dbt's sources.json: pass | warn | error."""
    for result in sources_json.get("results", []):
        if result.get("unique_id", "").endswith(f".raw.{domain}"):
            age_h = (result.get("max_loaded_at_time_ago_in_s") or 0) / 3600
            return result["status"], f"newest file version is {age_h:.1f} h old"
    return "error", f"raw.{domain} missing from dbt freshness results"


def _freshness_check(domain: str) -> dg.AssetChecksDefinition:
    @dg.asset_check(
        asset=dg.AssetKey(["raw", domain]),
        name="source_freshness",
        description="dbt source freshness: is the newest file version recent enough?",
    )
    def _check(dbt: DbtCliResource) -> dg.AssetCheckResult:
        invocation = dbt.cli(
            ["source", "freshness", "--select", f"source:raw.{domain}"], raise_on_error=False
        ).wait()
        sources_json = json.loads((invocation.target_path / "sources.json").read_text("utf-8"))
        status, detail = freshness_status(sources_json, domain)
        return dg.AssetCheckResult(
            passed=status == "pass",
            severity=dg.AssetCheckSeverity.ERROR
            if status == "error"
            else dg.AssetCheckSeverity.WARN,
            metadata={"status": status, "detail": detail},
        )

    return _check


# --- dbt: silver and gold models ------------------------------------------------------------


class Translator(DagsterDbtTranslator):
    """Models keyed by schema (silver/gold/ref); dbt sources keep [source, table]."""

    def get_asset_key(self, dbt_resource_props: Mapping[str, Any]) -> dg.AssetKey:
        if dbt_resource_props["resource_type"] in ("model", "seed", "snapshot"):
            schema = dbt_resource_props["config"].get("schema") or "main"
            return dg.AssetKey([schema, dbt_resource_props["name"]])
        return super().get_asset_key(dbt_resource_props)

    def get_group_name(self, dbt_resource_props: Mapping[str, Any]) -> str | None:
        return dbt_resource_props["config"].get("schema") or "dbt"


@dbt_assets(manifest=dbt_project.manifest_path, dagster_dbt_translator=Translator())
def dbt_models(context: dg.AssetExecutionContext, dbt: DbtCliResource):
    yield from dbt.cli(["build"], context=context).stream()


# --- exports ---------------------------------------------------------------------------------


def _export_asset(table: str) -> dg.AssetsDefinition:
    schema, name = table.split(".", 1)

    @dg.asset(
        name=name,
        key_prefix="exports",
        group_name="exports",
        deps=[dg.AssetKey([schema, name])],
        description=f"data/exports/{name}.csv",
        kinds={"csv"},
    )
    def _asset() -> dg.MaterializeResult:
        with duckdb.connect(str(DEFAULT_DB), read_only=True) as con:
            out = export_table(con, table, DEFAULT_EXPORT_DIR)
            rows = con.execute(f"select count(*) from {table}").fetchone()[0]
        return dg.MaterializeResult(metadata={"path": str(out), "rows": rows})

    return _asset


# --- metrics: MetricFlow saved queries -> metrics.<name> ------------------------------------


@dg.asset(
    key=["metrics", "saved_queries"],
    group_name="metrics",
    deps=[dg.AssetKey(["gold", "mart_net_demand_floor"]),
          dg.AssetKey(["semantic", "metricflow_time_spine"])],
    description="Every dbt saved query (MetricFlow) materialized as metrics.<name>.",
    kinds={"python", "duckdb"},
)  # fmt: skip
def metric_tables(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    compiled = compile_sql(saved_query_names())
    rows = {}
    with duckdb.connect(str(DEFAULT_DB)) as con:
        for name, sql in compiled.items():
            rows[name] = materialize(con, name, sql)
            context.log.info(f"metrics.{name}: {rows[name]} rows")
    return dg.MaterializeResult(metadata={f"rows_{k}": v for k, v in rows.items()})


# --- jobs and schedules: one per source -----------------------------------------------------


def source_job(source: SourceConfig):
    """Everything downstream of the source's bronze asset, incl. dbt tests and checks."""
    return dg.define_asset_job(
        name=f"{source.name}_daily",
        selection=dg.AssetSelection.assets(dg.AssetKey(["bronze", source.name])).downstream(),
        description=f"Download {source.name}, load raw.{source.domain}, dbt build, export.",
    )


JOBS = {name: source_job(s) for name, s in SOURCES.items()}
SCHEDULES = [
    dg.ScheduleDefinition(
        job=JOBS[name],
        cron_schedule=s.schedule_cron,
        execution_timezone="Asia/Tokyo",
        default_status=dg.DefaultScheduleStatus.STOPPED,  # switch on in the UI when ready
    )
    for name, s in SOURCES.items()
    if s.schedule_cron
]

defs = dg.Definitions(
    assets=[
        *(_bronze_asset(s) for s in SOURCES.values()),
        *(_raw_asset(d) for d in DOMAINS),
        dbt_models,
        *(_export_asset(t) for t in EXPORTS),
        metric_tables,
    ],
    asset_checks=[_freshness_check(d) for d in DOMAINS],
    jobs=list(JOBS.values()),
    schedules=SCHEDULES,
    resources={"dbt": DbtCliResource(project_dir=dbt_project)},
    executor=dg.in_process_executor,  # one process: DuckDB allows a single writer
)
