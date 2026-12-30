-- Values that cannot be right. Japan has no negative prices: 0.01 JPY/kWh is the floor.
-- The highest JEPX price so far was 251 JPY/kWh (January 2021), so 1000 is a loose cap.
-- area_price must name an area; every other metric is market-wide (area_code NULL).
select *
from {{ ref('spot_market') }}
where (quality_flag = 'ok' and (
       (metric in ('area_price', 'system_price') and (value < 0.01 or value > 1000))
    or (metric like '%volume' and value < 0)
  ))
  or (metric = 'area_price' and area_code is null)
  or (metric <> 'area_price' and area_code is not null)
