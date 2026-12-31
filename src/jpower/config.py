"""Load per-source reader config from config/sources.yaml.

One generic reader handles every CSV source; what differs per source (URL template,
encoding, rows to skip, expected headers, column map, units, time convention) lives in config.
Adding a source means adding a config entry, not a new class.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

from jpower.text import normalize

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "sources.yaml"

TimeConvention = Literal["period_start", "period_end"]
TimeFormat = Literal["hh:mm", "period_code"]
Frequency = Literal["daily", "monthly", "yearly", "fiscal_yearly"]


@dataclass(frozen=True)
class ScheduleSpec:
    """One Dagster schedule for a source: when to run (cron, JST) and which files to re-pull.

    Each run re-downloads every file period from today-``repull_days_back`` to
    today+``repull_days_ahead`` (JST). A frequent schedule can re-pull just the current
    file; a nightly one can re-pull months back to pick up final (revised) files.
    """

    name: str
    cron: str
    repull_days_back: int = 0
    repull_days_ahead: int = 0


@dataclass(frozen=True)
class ColumnSpec:
    """Where one source column goes: metric code, plus area and unit if they differ by column."""

    metric: str
    area: str | None = None
    unit: str | None = None


@dataclass(frozen=True)
class SourceConfig:
    name: str
    url_template: str
    frequency: Frequency
    domain: str = "area_supply"
    http_method: Literal["GET", "POST"] = "GET"
    form: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    filename: str | None = None
    schedules: list[ScheduleSpec] = field(default_factory=list)
    encoding: str = "utf-8"
    skip_rows: int = 0
    header_layouts: list[list[str]] = field(default_factory=list)
    time_convention: TimeConvention = "period_start"
    timeout_s: int = 60
    area_code: str | None = None
    date_column: str = "DATE"
    date_formats: list[str] = field(default_factory=lambda: ["%Y%m%d"])
    time_column: str = "TIME"
    time_format: TimeFormat = "hh:mm"
    unit: str = "MW"
    column_map: dict[str, str | dict[str, str]] = field(default_factory=dict)

    def column_spec(self, column: str) -> ColumnSpec:
        """Resolve a column_map entry: a bare metric code, or {metric, area, unit}."""
        entry = self.column_map[column]
        spec = ColumnSpec(entry) if isinstance(entry, str) else ColumnSpec(**entry)
        return ColumnSpec(spec.metric, spec.area or self.area_code, spec.unit or self.unit)


def _check(source: SourceConfig) -> SourceConfig:
    """Config mistakes fail at load time, not halfway through a backfill."""
    known = {normalize(h) for layout in source.header_layouts for h in layout}
    unmapped = [c for c in source.column_map if normalize(c) not in known]
    if unmapped:
        raise ValueError(f"{source.name}: column_map keys not in any header layout: {unmapped}")
    for column in source.column_map:
        try:
            source.column_spec(column)
        except TypeError as exc:  # unknown or missing key inside a {metric, area, unit} entry
            raise ValueError(f"{source.name}: bad column_map entry for {column!r}: {exc}") from exc
    return source


def load_sources(path: Path = DEFAULT_CONFIG) -> dict[str, SourceConfig]:
    """Return source configs keyed by name. Fails loudly on unknown or missing keys."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sources = raw.get("sources") or {}
    out = {}
    for name, cfg in sources.items():
        schedules = [ScheduleSpec(**s) for s in cfg.pop("schedules", None) or []]
        out[name] = _check(SourceConfig(name=name, schedules=schedules, **cfg))
    return out
