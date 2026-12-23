# Design requirements from operating experience

These are generic failure modes of scheduled ingestion jobs that pull public utility data files,
and the requirement each one sets for this platform. They describe patterns only.

**Clean-room rule:** this file names no system, table, config, URL or document from any employer.
Source-specific facts (file names, posting times, layouts) go in `SOURCES.md`, and only after they
have been verified from the public source itself.

| # | Failure mode | Requirement here | Roadmap step |
|---|---|---|---|
| 1 | Many sources run inside one job. One source's outage fails the whole job, and a fixed short retry loop re-runs every source, floods the log and delays other jobs. | One Dagster asset per source and area. Per-source retries with exponential backoff and a retry cap. A failure is isolated and reported with the source name. | 12 |
| 2 | Every source is pulled at the same fixed minute, but each publisher posts at its own time, so the late publishers always lag a full cycle. | Per-source `expected_arrival` in config. Schedules (or sensors) aligned to it. Freshness checks measured against each source's own expected arrival. | 12, 13 |
| 3 | A "today only" file rolls over to the new day shortly after midnight. If the job misses the narrow window between the last-hour post and the rollover, the last hour of the day is lost for good. | Never rely on timing windows. Every run also re-pulls the previous day (and the current month) from a file that keeps it, and upserts. A missing last hour is a quality-check failure, not a silent gap. | 6, 7 |
| 4 | Columns are mapped by position. A publisher adds columns, and values silently land in the wrong series for weeks. | Header-based mapping with expected layouts in config. An unknown layout fails the run and alerts. (Already in place for Kyushu: `header_layouts`.) | 4, 8 |
| 5 | Missing values are written as a sentinel number (e.g. -99). Every downstream sum, merge and alert then needs special cases. | Missing = NULL plus a quality flag. Sentinels are converted at the raw → silver boundary. | 6 |
| 6 | Two environments run the same pipeline at different times and end up with different gaps. Nobody notices until a consumer does. | Bronze keeps every download with `ingested_at`, so a re-run rebuilds any environment from the same files. A dbt test compares row counts and coverage per area/day. | 6, 7 |
| 7 | Backfills are manual: download by hand, reshape, import through a GUI, check by hand. | One CLI/Dagster backfill per source and date range (`--file` for hand-downloaded files, which already exists). Partitions make re-runs idempotent. | 12 |
| 8 | Alerting either says nothing or repeats every check for one outage, until people stop reading it. | Alert once per outage per source, escalate if it is still failing after N checks, and send a recovery message. Keep a run history table per source (start, end, rows, status, error). | 13 |
| 9 | When a publisher's site is down or blocks automated clients, the job loops on errors and nobody records that the cause is upstream. | Store HTTP status and error per attempt in the manifest. Classify failures (source down / blocked / schema / parse). Respect blocks: no spoofing, fall back to another public file or a hand download. | 1, 13 |

## To verify from public sources (before using in config)

- When each TSO's intraday file gets the previous half hour, per area: measure by polling, within each site's limits.
- Whether a "today only" file exists and when it rolls over, versus the monthly file that keeps history.
- Which files are revised later (preliminary → final), and how far back.
