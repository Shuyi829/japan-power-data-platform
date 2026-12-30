-- Daily time spine for MetricFlow (one row per day). Covers all data with room to grow.
select cast(range as date) as date_day
from range(date '2005-04-01', date '2031-04-01', interval 1 day)
