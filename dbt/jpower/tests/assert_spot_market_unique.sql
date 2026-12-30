-- One row per source, area (NULL = market-wide), half hour and metric.
select source, area_code, period_start_jst, metric, count(*) as n
from {{ ref('spot_market') }}
group by 1, 2, 3, 4
having count(*) > 1
