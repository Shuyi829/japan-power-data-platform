-- Kyushu supply and demand per half hour, one column per metric (average MW).
-- The readable, wide version of silver.area_supply for Kyushu. Metrics a file layout
-- does not have (thermal/biomass curtailment before April 2026) are NULL.
-- missing_metrics counts values that are NULL because the source cell was blank or invalid.
{% set metrics = [
    'demand', 'nuclear', 'thermal_lng', 'thermal_coal', 'thermal_oil', 'thermal_other',
    'hydro', 'geothermal', 'biomass', 'solar', 'wind', 'pumped_storage', 'battery',
    'interconnector_net_export', 'other', 'total_supply',
    'solar_curtailment', 'wind_curtailment', 'thermal_curtailment', 'biomass_curtailment',
] %}
select
    period_start_jst,
    {{ dbt.dateadd('minute', 30, 'period_start_jst') }} as period_end_jst,
    cast(period_start_jst as date) as date,
    {{ format_hhmm('period_start_jst') }} as time,
    {% for m in metrics %}
    max(case when metric = '{{ m }}' then value end) as {{ m }}_mw,
    {% endfor %}
    count(*) filter (where quality_flag <> 'ok') as missing_metrics
from {{ ref('area_supply') }}
where area_code = 'KYS'
group by period_start_jst
order by period_start_jst
