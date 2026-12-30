-- Contracted volume can never exceed the sell or buy bids in the same half hour.
with wide as (
    select
        period_start_jst,
        max(case when metric = 'contract_volume' then value end) as contract_volume,
        max(case when metric = 'sell_bid_volume' then value end) as sell_bid_volume,
        max(case when metric = 'buy_bid_volume' then value end) as buy_bid_volume
    from {{ ref('spot_market') }}
    where area_code is null and quality_flag = 'ok'
    group by 1
)
select *
from wide
where contract_volume > sell_bid_volume or contract_volume > buy_bid_volume
