import datetime as dt
from pathlib import Path

import duckdb
import pytest
import requests

from jpower.config import SourceConfig
from jpower.ingest.bronze import download, fiscal_year, ingest_file, periods_between, render_url

MONTHLY = SourceConfig(
    name="demo", url_template="https://example.com/data_{yyyymm}.csv", frequency="monthly"
)
T0 = dt.datetime(2026, 10, 22, 3, 0, 0)


class FakeResponse:
    def __init__(self, content: bytes, status_code: int = 200):
        self.content = content
        self.status_code = status_code


class FakeSession:
    """Returns queued responses (or raises queued exceptions) in order."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.urls: list[str] = []
        self.calls: list[tuple] = []

    def request(self, method, url, *, data, headers, timeout):
        self.urls.append(url)
        self.calls.append((method, url, data, headers))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def con():
    with duckdb.connect(":memory:") as c:
        yield c


def manifest(con):
    return con.execute(
        "select status, http_status, file_path from bronze.manifest order by downloaded_at_utc"
    ).fetchall()


def test_fiscal_year_starts_in_april():
    assert fiscal_year(dt.date(2026, 3, 31)) == 2025
    assert fiscal_year(dt.date(2026, 4, 1)) == 2026


def test_render_url_placeholders():
    src = SourceConfig(
        name="x", url_template="https://e.com/{yyyy}/{yyyymm}/{yyyymmdd}_{fy}", frequency="daily"
    )
    assert render_url(src, dt.date(2026, 2, 5)) == "https://e.com/2026/202602/20260205_2025"


def test_periods_between_one_date_per_month():
    days = periods_between(MONTHLY, dt.date(2026, 1, 15), dt.date(2026, 3, 1))
    assert [d.strftime("%Y%m") for d in days] == ["202601", "202602", "202603"]


def test_new_download_writes_raw_bytes_and_manifest(con, tmp_path: Path):
    raw = "日付,価格\n".encode("cp932")  # stored as-is, never re-encoded
    session = FakeSession(FakeResponse(raw))
    row = download(
        MONTHLY, dt.date(2026, 10, 1), con=con, bronze_root=tmp_path, session=session, now=T0
    )

    assert session.urls == ["https://example.com/data_202610.csv"]
    assert row.status == "new"
    assert row.file_path == "demo/202610/20261022T030000Z_data_202610.csv"
    assert (tmp_path / row.file_path).read_bytes() == raw
    assert manifest(con) == [("new", 200, row.file_path)]


def test_same_content_is_unchanged_and_not_stored_twice(con, tmp_path: Path):
    session = FakeSession(FakeResponse(b"a,b\n1,2\n"), FakeResponse(b"a,b\n1,2\n"))
    day = dt.date(2026, 10, 1)
    download(MONTHLY, day, con=con, bronze_root=tmp_path, session=session, now=T0)
    row = download(
        MONTHLY, day, con=con, bronze_root=tmp_path, session=session, now=T0 + dt.timedelta(hours=1)
    )

    assert row.status == "unchanged"
    assert row.file_path is None
    assert len(list(tmp_path.rglob("*.csv"))) == 1


def test_revised_content_is_kept_side_by_side(con, tmp_path: Path):
    session = FakeSession(FakeResponse(b"v1"), FakeResponse(b"v2"))
    day = dt.date(2026, 10, 1)
    download(MONTHLY, day, con=con, bronze_root=tmp_path, session=session, now=T0)
    download(
        MONTHLY, day, con=con, bronze_root=tmp_path, session=session, now=T0 + dt.timedelta(hours=1)
    )

    assert [r[0] for r in manifest(con)] == ["new", "new"]
    assert len(list(tmp_path.rglob("*.csv"))) == 2


def test_http_error_is_recorded_and_raised(con, tmp_path: Path):
    session = FakeSession(FakeResponse(b"not found", status_code=404))
    with pytest.raises(RuntimeError, match="HTTP 404"):
        download(
            MONTHLY, dt.date(2026, 10, 1), con=con, bronze_root=tmp_path, session=session, now=T0
        )

    assert manifest(con) == [("error", 404, None)]
    assert not list(tmp_path.rglob("*.csv"))


def test_network_failure_is_recorded_and_raised(con, tmp_path: Path):
    session = FakeSession(requests.ConnectionError("timed out"))
    with pytest.raises(requests.ConnectionError):
        download(
            MONTHLY, dt.date(2026, 10, 1), con=con, bronze_root=tmp_path, session=session, now=T0
        )

    assert manifest(con) == [("error", None, None)]


def test_manual_file_is_stored_like_a_download(con, tmp_path: Path):
    local = tmp_path / "eria_jukyu_202610_09.csv"
    local.write_bytes(b"raw bytes")
    bronze_root = tmp_path / "bronze"

    first = ingest_file(
        MONTHLY, dt.date(2026, 10, 27), local, con=con, bronze_root=bronze_root, downloaded_at=T0
    )
    again = ingest_file(
        MONTHLY,
        dt.date(2026, 10, 1),
        local,
        con=con,
        bronze_root=bronze_root,
        downloaded_at=T0 + dt.timedelta(hours=1),
    )

    assert first.status == "new" and first.period_key == "202610"
    assert first.file_path == "demo/202610/20261022T030000Z_eria_jukyu_202610_09.csv"
    assert (bronze_root / first.file_path).read_bytes() == b"raw bytes"
    assert again.status == "unchanged"
    methods = con.execute("select distinct method, http_status from bronze.manifest").fetchall()
    assert methods == [("manual", None)]


POST_YEARLY = SourceConfig(
    name="post_demo",
    url_template="https://example.com/_download.php",
    frequency="fiscal_yearly",
    http_method="POST",
    form={"dir": "spot_summary", "file": "spot_summary_{fy}.csv"},
    headers={"Referer": "https://example.com/spot/"},
    filename="spot_summary_{fy}.csv",
)


def test_post_form_download_uses_fiscal_year(con, tmp_path: Path):
    session = FakeSession(FakeResponse(b"a,b\n1,2\n"))
    row = download(
        POST_YEARLY, dt.date(2027, 2, 1), con=con, bronze_root=tmp_path, session=session, now=T0
    )
    method, url, data, headers = session.calls[0]
    assert method == "POST"
    assert url == "https://example.com/_download.php"
    assert data == {"dir": "spot_summary", "file": "spot_summary_2026.csv"}  # Feb 2027 = FY2026
    assert headers == {"Referer": "https://example.com/spot/"}
    assert row.period_key == "FY2026"
    assert row.file_path.endswith("_spot_summary_2026.csv")
    assert row.url == (
        "https://example.com/_download.php (POST dir=spot_summary&file=spot_summary_2026.csv)"
    )


def test_get_download_sends_no_form(con, tmp_path: Path):
    session = FakeSession(FakeResponse(b"x"))
    download(MONTHLY, dt.date(2026, 10, 1), con=con, bronze_root=tmp_path, session=session, now=T0)
    assert session.calls[0][0] == "GET"
    assert session.calls[0][2] is None


def test_empty_body_is_an_error_not_a_new_file(con, tmp_path: Path):
    session = FakeSession(FakeResponse(b""))
    with pytest.raises(RuntimeError, match="empty response"):
        download(
            POST_YEARLY, dt.date(2026, 4, 1), con=con, bronze_root=tmp_path, session=session,
            now=T0,
        )  # fmt: skip
    assert manifest(con) == [("error", 200, None)]
    assert not list(tmp_path.rglob("*.csv"))


def test_fiscal_yearly_periods_between():
    days = periods_between(POST_YEARLY, dt.date(2025, 3, 31), dt.date(2026, 4, 1))
    assert days == [dt.date(2025, 3, 31), dt.date(2025, 4, 1), dt.date(2026, 4, 1)]
