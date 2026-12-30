"""Dagster definitions: graph shape, per-source jobs and schedules, re-pull windows."""

import dataclasses
import datetime as dt

import dagster as dg
import pytest

from jpower.ingest.bronze import period_key
from jpower.orchestration.definitions import SOURCES, defs, freshness_status, repull_days


def keys(job_name: str) -> set[str]:
    job = defs.resolve_job_def(job_name)
    return {"/".join(k.path) for k in job.asset_layer.selected_asset_keys}


def test_definitions_load():
    dg.Definitions.validate_loadable(defs)


def test_every_source_has_a_job_and_schedule():
    schedules = {s.name: s for s in defs.get_repository_def().schedule_defs}
    for name, source in SOURCES.items():
        assert defs.resolve_job_def(f"{name}_daily")
        schedule = schedules[f"{name}_daily_schedule"]
        assert schedule.cron_schedule == source.schedule_cron
        assert schedule.execution_timezone == "Asia/Tokyo"


def test_kyushu_job_runs_bronze_to_export():
    assert keys("kyushu_area_supply_daily") == {
        "bronze/kyushu_area_supply",
        "raw/area_supply",
        "silver/area_supply",
        "gold/kyushu_demand_30min",
        "gold/kyushu_supply_30min",
        "gold/mart_net_demand_floor",
        "exports/kyushu_demand_30min",
        "exports/kyushu_supply_30min",
        "exports/mart_net_demand_floor",
        "metrics/saved_queries",
    }


def test_jepx_job_never_downloads_kyushu():
    """One source's job never re-downloads another source; shared marts are rebuilt."""
    assert keys("jepx_spot_daily") == {
        "bronze/jepx_spot",
        "raw/spot_market",
        "silver/spot_market",
        "gold/mart_net_demand_floor",
        "exports/mart_net_demand_floor",
        "metrics/saved_queries",
    }


def test_raw_tables_have_freshness_checks():
    checks = defs.get_repository_def().asset_graph.asset_check_keys
    freshness = {"/".join(c.asset_key.path) for c in checks if c.name == "source_freshness"}
    assert freshness == {"raw/area_supply", "raw/spot_market"}


def test_kyushu_repulls_current_month_and_three_before():
    days = repull_days(SOURCES["kyushu_area_supply"], dt.date(2026, 12, 30))
    assert [period_key(SOURCES["kyushu_area_supply"], d) for d in days] == [
        "202609", "202610", "202611", "202612",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (dt.date(2026, 12, 30), ["FY2026"]),
        (dt.date(2027, 3, 31), ["FY2026", "FY2027"]),  # tomorrow is 1 April: new file
        (dt.date(2027, 4, 1), ["FY2026", "FY2027"]),  # yesterday was 31 March: old file
    ],
)
def test_jepx_repull_crosses_fiscal_year(today, expected):
    source = SOURCES["jepx_spot"]
    assert [period_key(source, d) for d in repull_days(source, today)] == expected


def test_repull_window_defaults_to_today_only():
    source = dataclasses.replace(SOURCES["kyushu_area_supply"], repull_days_back=0)
    assert repull_days(source, dt.date(2026, 12, 30)) == [dt.date(2026, 12, 30)]


def test_freshness_status_from_dbt_results():
    sources_json = {
        "results": [
            {"unique_id": "source.jpower.raw.area_supply", "status": "warn",
             "max_loaded_at_time_ago_in_s": 30 * 3600},
        ]
    }  # fmt: skip
    assert freshness_status(sources_json, "area_supply") == (
        "warn",
        "newest file version is 30.0 h old",
    )
    assert freshness_status(sources_json, "spot_market")[0] == "error"
