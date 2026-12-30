"""JEPX day-ahead (spot) summary CSV, parsed with the generic reader and the repo config.

Fixture: the first 7 days (1-7 April 2026) of spot_summary_2026.csv, bytes unchanged.
"""

from pathlib import Path

import pandas as pd
import pytest

from jpower.config import load_sources
from jpower.readers.csv_reader import SchemaMismatchError, parse_csv

FIXTURE = Path(__file__).parent / "fixtures" / "jepx" / "spot_summary_2026_head.csv"
SOURCE = load_sources()["jepx_spot"]
LINES = FIXTURE.read_bytes().decode("cp932").splitlines()
HEADER = LINES[0]
AREAS = {"HKD", "THK", "TKY", "CHB", "HKR", "KNS", "CGK", "SKK", "KYS"}


def synthetic(*rows: str, header: str = HEADER) -> bytes:
    return "\r\n".join([header, *rows]).encode("cp932")


@pytest.fixture(scope="module")
def parsed() -> pd.DataFrame:
    return parse_csv(SOURCE, FIXTURE.read_bytes())


def test_fixture_shape_and_flags(parsed):
    assert len(parsed) == 7 * 48 * 17  # 7 days, 48 periods, 17 value columns
    assert set(parsed["quality_flag"]) == {"ok"}
    assert not parsed.duplicated(["area_code", "period_start_jst", "metric"]).any()


def test_area_prices_carry_their_area_and_market_columns_have_none(parsed):
    prices = parsed[parsed["metric"] == "area_price"]
    assert set(prices["area_code"]) == AREAS
    assert set(prices["unit"]) == {"JPY/kWh"}
    market = parsed[parsed["metric"] != "area_price"]
    assert market["area_code"].isna().all()
    assert set(market.loc[market["metric"] == "system_price", "unit"]) == {"JPY/kWh"}
    assert set(market.loc[market["metric"].str.endswith("volume"), "unit"]) == {"kWh"}


def test_period_codes_become_period_start(parsed):
    kys = parsed[(parsed["metric"] == "area_price") & (parsed["area_code"] == "KYS")]
    kys = kys.set_index("period_start_jst")["value"]
    assert kys.index.min() == pd.Timestamp("2026-04-01 00:00")  # code 1
    assert kys[pd.Timestamp("2026-04-01 00:00")] == 8.78
    assert kys.index.max() == pd.Timestamp("2026-04-07 23:30")  # code 48
    assert kys[pd.Timestamp("2026-04-07 23:30")] == 19.66
    # Midday floor price in Kyushu while the system price stays higher (market split)
    assert kys[pd.Timestamp("2026-04-02 10:00")] == 0.01  # 2 April, code 21
    system = parsed[parsed["metric"] == "system_price"].set_index("period_start_jst")["value"]
    assert system[pd.Timestamp("2026-04-02 10:00")] == 13.50


def test_half_hours_are_contiguous(parsed):
    periods = parsed.loc[parsed["metric"] == "system_price", "period_start_jst"].sort_values()
    assert (periods.diff().dropna() == pd.Timedelta(minutes=30)).all()
    assert len(periods) == 7 * 48


def test_utc_is_jst_minus_nine_hours(parsed):
    diff = parsed["period_start_jst"] - parsed["period_start_utc"]
    assert (diff == pd.Timedelta(hours=9)).all()


def test_contract_volume_never_exceeds_bids(parsed):
    wide = parsed[parsed["area_code"].isna()].pivot(
        index="period_start_jst", columns="metric", values="value"
    )
    assert (wide["contract_volume"] <= wide["sell_bid_volume"]).all()
    assert (wide["contract_volume"] <= wide["buy_bid_volume"]).all()


@pytest.mark.parametrize("code", ["0", "49", "1.5", "１時"])
def test_period_code_outside_1_to_48_fails(code):
    row = LINES[1].split(",")
    row[1] = code
    with pytest.raises(ValueError, match="period codes outside 1..48"):
        parse_csv(SOURCE, synthetic(",".join(row)))


def test_new_area_column_fails_loudly():
    header = HEADER.replace(
        "エリアプライス九州(円/kWh)", "エリアプライス九州(円/kWh),エリアプライス沖縄(円/kWh)"
    )
    with pytest.raises(SchemaMismatchError, match=r"unexpected \[エリアプライス沖縄"):
        parse_csv(SOURCE, synthetic(LINES[1] + ",9.99", header=header))


def test_blank_price_becomes_null_with_flag():
    row = LINES[1].split(",")
    row[5] = ""  # system price
    out = parse_csv(SOURCE, synthetic(",".join(row)))
    system = out[out["metric"] == "system_price"].iloc[0]
    assert system["quality_flag"] == "missing"
    assert pd.isna(system["value"])
