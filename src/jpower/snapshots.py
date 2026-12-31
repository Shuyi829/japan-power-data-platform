"""Parquet snapshots: read copies of the warehouse, so readers never block the pipeline.

DuckDB lets one process write a database file only while no other process has it open.
The pipeline keeps writing data/japan_power.duckdb; at the end of every run it exports the
readable layers here as Parquet:

    data/snapshots/<schema>/<table>.parquet     schemas: ref, silver, gold, metrics

Each file is written under a temporary name, then swapped in, so a reader sees either the
old or the new snapshot, never a half-written one. Readers (DuckDB UI, Streamlit) open an
in-memory DuckDB with one view per file (``open_snapshots``): same names as the warehouse
(``gold.mart_net_demand_floor``), no lock on the pipeline's database.

Usage:

    uv run python -m jpower.snapshots            # export now
    uv run python -m jpower.snapshots --ui       # DuckDB UI on the snapshots (Ctrl+C to stop)
"""

import argparse
import os
import time
from pathlib import Path

import duckdb

from jpower.config import PROJECT_ROOT
from jpower.ingest.bronze import DEFAULT_DB

DEFAULT_SNAPSHOT_DIR = PROJECT_ROOT / "data" / "snapshots"
SCHEMAS = ("ref", "silver", "gold", "metrics")  # raw/bronze keep every file version: not exported


def snapshot_tables(con: duckdb.DuckDBPyConnection) -> list[tuple[str, str]]:
    """(schema, table) of every table and view in the exported schemas."""
    placeholders = ", ".join("?" for _ in SCHEMAS)
    return con.execute(
        f"""
        select schema_name, table_name from duckdb_tables()
        where database_name = current_database() and schema_name in ({placeholders})
        union
        select schema_name, view_name from duckdb_views()
        where database_name = current_database() and schema_name in ({placeholders})
          and not internal
        order by 1, 2
        """,
        [*SCHEMAS, *SCHEMAS],
    ).fetchall()


def _swap_in(tmp: Path, target: Path, attempts: int = 10) -> None:
    """Replace target with tmp. On Windows a reader mid-query can hold the file briefly."""
    for i in range(attempts):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.5)


def export_snapshots(con: duckdb.DuckDBPyConnection, out_dir: Path) -> dict[str, int]:
    """Write every exported table to <out_dir>/<schema>/<table>.parquet. Returns row counts."""
    rows: dict[str, int] = {}
    for schema, table in snapshot_tables(con):
        target = out_dir / schema / f"{table}.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".parquet.tmp")
        con.execute(
            f'copy (select * from "{schema}"."{table}") to \'{tmp.as_posix()}\' '
            "(format parquet, compression zstd)"
        )
        _swap_in(tmp, target)
        rows[f"{schema}.{table}"] = con.execute(
            f'select count(*) from "{schema}"."{table}"'
        ).fetchone()[0]
    return rows


def open_snapshots(snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR) -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB with a view per snapshot file, named like the warehouse tables."""
    con = duckdb.connect()
    for path in sorted(snapshot_dir.glob("*/*.parquet")):
        schema, table = path.parent.name, path.stem
        con.execute(f'create schema if not exists "{schema}"')
        con.execute(
            f'create or replace view "{schema}"."{table}" as '
            f"select * from read_parquet('{path.as_posix()}')"
        )
    return con


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export or browse Parquet snapshots.")
    parser.add_argument("--ui", action="store_true", help="open the DuckDB UI on the snapshots")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_SNAPSHOT_DIR)
    args = parser.parse_args(argv)

    if args.ui:
        con = open_snapshots(args.out_dir)
        con.execute("call start_ui()")
        print("DuckDB UI on the snapshots (read copies; the pipeline is never blocked).")
        print("Snapshots refresh after each pipeline run; reload a query to see new data.")
        print("Press Ctrl+C to stop.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    with duckdb.connect(str(args.db), read_only=True) as con:
        rows = export_snapshots(con, args.out_dir)
    for name, n in rows.items():
        print(f"{name}: {n} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
