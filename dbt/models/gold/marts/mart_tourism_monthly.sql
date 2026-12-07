with monthly as (
    select
        year, month, reporting_month,
        sum(arrivals_by_air) as arrivals_by_air,
        sum(arrivals_by_sea) as arrivals_by_sea,
        sum(total_arrivals) as total_arrivals,
        case when count(previous_year_arrivals) = count(*) then sum(previous_year_arrivals) end as previous_year_arrivals
    from {{ ref('fact_tourism_arrivals') }}
    group by year, month, reporting_month
), cumulative as (
    select
        monthly.*,
        count(*) over ytd_window as months_observed_ytd,
        count(previous_year_arrivals) over ytd_window as prior_months_observed_ytd,
        case when count(*) over ytd_window = month then sum(total_arrivals) over ytd_window end as calculated_ytd_arrivals,
        case when count(previous_year_arrivals) over ytd_window = month
            then sum(previous_year_arrivals) over ytd_window end as calculated_previous_year_ytd_arrivals
    from monthly
    window ytd_window as (partition by year order by month rows between unbounded preceding and current row)
)
select
    cumulative.*,
    {{ growth_pct('cumulative.total_arrivals', 'cumulative.previous_year_arrivals') }} as calculated_yoy_change_pct,
    {{ growth_pct('calculated_ytd_arrivals', 'calculated_previous_year_ytd_arrivals') }} as calculated_ytd_change_pct,
    summary.published_yoy_change_pct,
    summary.published_ytd_arrivals,
    summary.published_previous_year_ytd_arrivals,
    summary.published_ytd_change_pct,
    summary.validation_status
from cumulative
left join {{ ref('stg_tourism_monthly_summary') }} as summary using (year, month)
