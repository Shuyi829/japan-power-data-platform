-- Latest published JEPX day-ahead value per area, half hour and metric.
-- Market-wide metrics (system_price, volumes) have area_code NULL; area_price has one
-- row per area. As in area_supply, the most recent file version wins.
select
    source,
    area_code,
    period_start_jst,
    period_start_utc,
    metric,
    value,
    unit,
    quality_flag,
    downloaded_at_utc,
    file_path
from {{ source('raw', 'spot_market') }}
qualify row_number() over (
    partition by source, area_code, period_start_jst, metric
    order by downloaded_at_utc desc, loaded_at_utc desc
) = 1
