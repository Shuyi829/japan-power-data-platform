-- Net demand vs day-ahead price per area and half hour: when does the price hit the floor?
-- net_demand = demand - solar - wind (what the rest of the fleet must cover). In Japan
-- the day-ahead price cannot go below 0.01 JPY/kWh, so low net demand shows up as floor
-- periods, curtailment and a split from the system price instead of negative prices.
-- Driven by area_supply (one row per supply half hour); price columns are NULL where
-- JEPX has no result yet. Covers every area in area_supply (Kyushu for now).
with supply as (
    select
        area_code,
        period_start_jst,
        max(case when metric = 'demand' then value end) as demand_mw,
        max(case when metric = 'solar' then value end) as solar_mw,
        max(case when metric = 'wind' then value end) as wind_mw,
        max(case when metric = 'solar_curtailment' then value end) as solar_curtailment_mw,
        max(case when metric = 'wind_curtailment' then value end) as wind_curtailment_mw
    from {{ ref('area_supply') }}
    group by 1, 2
),

prices as (
    select
        period_start_jst,
        area_code,
        value as area_price_jpy_kwh
    from {{ ref('spot_market') }}
    where metric = 'area_price' and quality_flag = 'ok'
),

system_price as (
    select
        period_start_jst,
        value as system_price_jpy_kwh
    from {{ ref('spot_market') }}
    where metric = 'system_price' and quality_flag = 'ok'
)

select
    s.area_code,
    s.period_start_jst,
    cast(s.period_start_jst as date) as date,
    {{ format_hhmm('s.period_start_jst') }} as time,
    extract(hour from s.period_start_jst) as hour,
    extract(month from s.period_start_jst) as month,
    case when extract(month from s.period_start_jst) >= 4
         then extract(year from s.period_start_jst)
         else extract(year from s.period_start_jst) - 1 end as fiscal_year,
    s.demand_mw,
    s.solar_mw,
    s.wind_mw,
    s.demand_mw - s.solar_mw - s.wind_mw as net_demand_mw,
    (s.solar_mw + s.wind_mw) / nullif(s.demand_mw, 0) as renewable_share,
    s.solar_curtailment_mw,
    s.wind_curtailment_mw,
    p.area_price_jpy_kwh,
    sp.system_price_jpy_kwh,
    p.area_price_jpy_kwh - sp.system_price_jpy_kwh as spread_to_system_jpy_kwh,
    p.area_price_jpy_kwh <= 0.01 as is_floor,
    p.area_price_jpy_kwh <> sp.system_price_jpy_kwh as is_split_from_system
from supply as s
left join prices as p
    on p.area_code = s.area_code and p.period_start_jst = s.period_start_jst
left join system_price as sp
    on sp.period_start_jst = s.period_start_jst
order by s.area_code, s.period_start_jst
