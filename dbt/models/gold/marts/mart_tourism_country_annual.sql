with annual as (
    select
        year,
        country_key,
        count(distinct month) as months_observed,
        sum(arrivals_by_air) as arrivals_by_air,
        sum(arrivals_by_sea) as arrivals_by_sea,
        sum(total_arrivals) as total_arrivals,
        case when count(previous_year_arrivals) = count(*) then sum(previous_year_arrivals) end as previous_year_arrivals
    from {{ ref('fact_tourism_arrivals') }}
    group by year, country_key
)
select
    annual.*,
    countries.country_name,
    countries.is_unknown,
    months_observed = 12 as has_complete_year,
    {{ growth_pct('total_arrivals', 'previous_year_arrivals') }} as calculated_yoy_change_pct
from annual
left join {{ ref('dim_country') }} as countries using (country_key)
