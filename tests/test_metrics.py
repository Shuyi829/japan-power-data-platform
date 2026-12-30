"""Semantic layer: saved queries compile through MetricFlow and land in metrics.<name>."""

import duckdb
import pytest

from jpower.metrics import clean_column, compile_sql, materialize, saved_query_names

EXPECTED = {"floor_by_month", "floor_by_fiscal_year", "floor_by_hour", "floor_by_day"}


def test_saved_queries_are_defined():
    assert set(saved_query_names()) == EXPECTED


def test_every_saved_query_compiles():
    sql = compile_sql(sorted(EXPECTED))
    assert set(sql) == EXPECTED
    assert all("mart_net_demand_floor" in s for s in sql.values())
    # floor_share is a ratio of floor half hours to priced half hours, not an average
    assert "is_floor" in sql["floor_by_month"]


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("area_period__area_code", "area_code"),
        ("metric_time__month", "month"),
        ("floor_share", "floor_share"),
    ],
)
def test_metricflow_prefixes_are_dropped(raw, clean):
    assert clean_column(raw) == clean


def test_materialize_creates_metrics_table():
    with duckdb.connect(":memory:") as con:
        sql = "select 'KYS' as area_period__area_code, 0.25 as floor_share"
        assert materialize(con, "demo", sql) == 1
        assert con.execute("select area_code, floor_share from metrics.demo").fetchall() == [
            ("KYS", 0.25)
        ]


def test_materialize_rejects_odd_names():
    with duckdb.connect(":memory:") as con, pytest.raises(ValueError):
        materialize(con, "x; drop table y", "select 1")
