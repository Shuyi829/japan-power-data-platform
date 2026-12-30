"""Materialize the dbt saved queries (MetricFlow) as tables in the ``metrics`` schema.

Metrics are defined once, in dbt/jpower/models/semantic/_semantic.yml. MetricFlow compiles
each saved query to SQL; this module runs that SQL and stores the result as
``metrics.<saved_query>`` so the Evidence site (and anything else) reads metric values
without re-implementing them. Column names drop MetricFlow's prefixes:
``area_period__area_code`` -> ``area_code``, ``metric_time__month`` -> ``month``.

Needs `dbt parse` (target/semantic_manifest.json) and a built `mart_net_demand_floor`.

Usage:

    uv run python -m jpower.metrics                 # every saved query
    uv run python -m jpower.metrics --query floor_by_month
"""

import argparse
import json
import re
from pathlib import Path

import duckdb

from jpower.config import PROJECT_ROOT
from jpower.ingest.bronze import DEFAULT_DB

DBT_DIR = PROJECT_ROOT / "dbt" / "jpower"
SEMANTIC_MANIFEST = DBT_DIR / "target" / "semantic_manifest.json"
PREFIXES = re.compile(r"^(area_period__|metric_time__)")
NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def saved_query_names(manifest_path: Path = SEMANTIC_MANIFEST) -> list[str]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return [q["name"] for q in manifest.get("saved_queries", [])]


def compile_sql(names: list[str], project_dir: Path = DBT_DIR) -> dict[str, str]:
    """SQL MetricFlow generates for each saved query (no database access needed)."""
    from dbt_metricflow.cli.cli_configuration import CLIConfiguration
    from metricflow.engine.metricflow_engine import MetricFlowQueryRequest

    cfg = CLIConfiguration()
    cfg.setup(dbt_profiles_path=project_dir, dbt_project_path=project_dir,
              configure_file_logging=False)  # fmt: skip
    out = {}
    for name in names:
        request = MetricFlowQueryRequest.create(saved_query_name=name)
        out[name] = cfg.mf.explain(mf_request=request).sql_statement.without_descriptions.sql
    return out


def clean_column(name: str) -> str:
    return PREFIXES.sub("", name)


def materialize(con: duckdb.DuckDBPyConnection, name: str, sql: str) -> int:
    """Create or replace metrics.<name> from the compiled SQL. Returns the row count."""
    if not NAME.fullmatch(name):
        raise ValueError(f"not a valid saved query name: {name!r}")
    columns = [d[0] for d in con.execute(f"select * from ({sql}) limit 0").description]
    select = ", ".join(f'"{c}" as "{clean_column(c)}"' for c in columns)
    con.execute("create schema if not exists metrics")
    con.execute(f"create or replace table metrics.{name} as select {select} from ({sql})")
    return con.execute(f"select count(*) from metrics.{name}").fetchone()[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Materialize MetricFlow saved queries.")
    parser.add_argument("--query", action="append", help="saved query name (default: all)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args(argv)

    names = args.query or saved_query_names()
    compiled = compile_sql(names)
    with duckdb.connect(str(args.db)) as con:
        for name, sql in compiled.items():
            print(f"metrics.{name}: {materialize(con, name, sql)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
