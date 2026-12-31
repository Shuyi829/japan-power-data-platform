"""Parquet snapshots: exported per schema, swapped in whole, readable without the warehouse."""

from pathlib import Path

import duckdb
import pytest

from jpower.snapshots import export_snapshots, open_snapshots, snapshot_tables


@pytest.fixture
def warehouse(tmp_path: Path):
    db = tmp_path / "w.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("create schema gold; create schema metrics; create schema raw")
        con.execute("create table gold.mart as select range as id, range * 2 as v from range(5)")
        con.execute("create view metrics.summary as select count(*) as n from gold.mart")
        con.execute("create table raw.every_version as select 1 as x")
    return db


def test_exports_readable_schemas_only(warehouse, tmp_path):
    with duckdb.connect(str(warehouse), read_only=True) as con:
        assert snapshot_tables(con) == [("gold", "mart"), ("metrics", "summary")]
        rows = export_snapshots(con, tmp_path / "snap")
    assert rows == {"gold.mart": 5, "metrics.summary": 1}
    assert sorted(p.relative_to(tmp_path / "snap").as_posix()
                  for p in (tmp_path / "snap").rglob("*.parquet")) == [
        "gold/mart.parquet", "metrics/summary.parquet",
    ]  # fmt: skip
    assert not list((tmp_path / "snap").rglob("*.tmp"))  # temp files swapped in, none left


def test_readers_use_warehouse_names_without_opening_the_database(warehouse, tmp_path):
    with duckdb.connect(str(warehouse), read_only=True) as con:
        export_snapshots(con, tmp_path / "snap")
    reader = open_snapshots(tmp_path / "snap")
    # The pipeline can still open its database for writing while a reader is open.
    with duckdb.connect(str(warehouse)) as writer:
        writer.execute("insert into gold.mart values (99, 198)")
    assert reader.execute("select sum(v) from gold.mart").fetchone()[0] == 20
    assert reader.execute("select n from metrics.summary").fetchone()[0] == 5
    reader.close()


def test_re_export_replaces_snapshot(warehouse, tmp_path):
    snap = tmp_path / "snap"
    with duckdb.connect(str(warehouse), read_only=True) as con:
        export_snapshots(con, snap)
    with duckdb.connect(str(warehouse)) as con:
        con.execute("insert into gold.mart values (99, 198)")
        export_snapshots(con, snap)
    with open_snapshots(snap) as reader:
        assert reader.execute("select count(*) from gold.mart").fetchone()[0] == 6
