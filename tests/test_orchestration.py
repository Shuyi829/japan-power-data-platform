"""Dagster definitions: graph shape, per-source jobs and schedules, re-pull windows."""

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


SCHEDULES = {s.name: s for s in defs.get_repository_def().schedule_defs}


def run_config(schedule_name: str) -> dict:
    """The run config a tick of this schedule would launch with."""
    data = SCHEDULES[schedule_name].evaluate_tick(dg.build_schedule_context())
    return data.run_requests[0].run_config


def window(schedule_name: str) -> dict:
    return next(iter(run_config(schedule_name)["ops"].values()))["config"]


def test_every_configured_schedule_exists_and_runs():
    for name, source in SOURCES.items():
        assert defs.resolve_job_def(f"{name}_refresh")
        assert source.schedules
        for spec in source.schedules:
            schedule = SCHEDULES[f"{name}_{spec.name}"]
            assert schedule.job_name == f"{name}_refresh"
            assert schedule.cron_schedule == spec.cron
            assert schedule.execution_timezone == "Asia/Tokyo"
            assert schedule.default_status == dg.DefaultScheduleStatus.RUNNING
            assert window(schedule.name) == {
                "days_back": spec.repull_days_back,
                "days_ahead": spec.repull_days_ahead,
            }


def test_kyushu_runs_every_half_hour_and_repulls_months_nightly():
    assert SCHEDULES["kyushu_area_supply_every_30min"].cron_schedule == "10,40 * * * *"
    assert window("kyushu_area_supply_every_30min")["days_back"] == 1
    assert window("kyushu_area_supply_nightly_3_months")["days_back"] == 92


def test_schedule_run_config_is_valid_for_the_job():
    job = defs.resolve_job_def("kyushu_area_supply_refresh")
    for name in ("kyushu_area_supply_every_30min", "kyushu_area_supply_nightly_3_months"):
        assert dg.validate_run_config(job, run_config(name))


def test_kyushu_job_runs_bronze_to_export():
    assert keys("kyushu_area_supply_refresh") == {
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
        "snapshots/parquet",
    }


def test_jepx_job_never_downloads_kyushu():
    """One source's job never re-downloads another source; shared marts are rebuilt."""
    assert keys("jepx_spot_refresh") == {
        "bronze/jepx_spot",
        "raw/spot_market",
        "silver/spot_market",
        "gold/mart_net_demand_floor",
        "exports/mart_net_demand_floor",
        "metrics/saved_queries",
        "snapshots/parquet",
    }


def test_raw_tables_have_freshness_checks():
    checks = defs.get_repository_def().asset_graph.asset_check_keys
    freshness = {"/".join(c.asset_key.path) for c in checks if c.name == "source_freshness"}
    assert freshness == {"raw/area_supply", "raw/spot_market"}


KYS = SOURCES["kyushu_area_supply"]


def test_kyushu_nightly_repulls_current_month_and_three_before():
    days = repull_days(KYS, dt.date(2026, 12, 30), back=92, ahead=0)
    assert [period_key(KYS, d) for d in days] == ["202609", "202610", "202611", "202612"]


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (dt.date(2026, 12, 30), ["202612"]),  # one request most of the month
        (dt.date(2027, 1, 1), ["202612", "202701"]),  # 1st: finish the previous month too
    ],
)
def test_kyushu_half_hourly_pulls_current_month(today, expected):
    assert [period_key(KYS, d) for d in repull_days(KYS, today, back=1, ahead=0)] == expected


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
    assert [period_key(source, d) for d in repull_days(source, today, 1, 1)] == expected


def test_repull_window_of_zero_is_today_only():
    assert repull_days(KYS, dt.date(2026, 12, 30), 0, 0) == [dt.date(2026, 12, 30)]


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
