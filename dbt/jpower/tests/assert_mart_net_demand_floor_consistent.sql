-- One row per area and half hour; net demand and flags agree with their inputs.
with dupes as (
    select area_code, period_start_jst, 'duplicate' as problem
    from {{ ref('mart_net_demand_floor') }}
    group by 1, 2
    having count(*) > 1
),
bad as (
    select area_code, period_start_jst,
        case
            when abs(net_demand_mw - (demand_mw - solar_mw - wind_mw)) > 0.001 then 'net_demand'
            when is_floor <> (area_price_jpy_kwh <= 0.01) then 'is_floor'
            when area_price_jpy_kwh < 0.01 then 'below_floor'
        end as problem
    from {{ ref('mart_net_demand_floor') }}
)
select * from dupes
union all
select * from bad where problem is not null
