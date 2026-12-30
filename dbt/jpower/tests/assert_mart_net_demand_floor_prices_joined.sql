-- Every supply half hour inside the JEPX date range must have both prices: a NULL there
-- means the join keys (area code, period start) disagree between the two sources.
with jepx_range as (
    select min(period_start_jst) as first_period, max(period_start_jst) as last_period
    from {{ ref('spot_market') }}
)
select m.area_code, m.period_start_jst
from {{ ref('mart_net_demand_floor') }} as m, jepx_range as r
where m.period_start_jst between r.first_period and r.last_period
  and (m.area_price_jpy_kwh is null or m.system_price_jpy_kwh is null)
