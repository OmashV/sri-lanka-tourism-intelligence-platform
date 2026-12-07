with monthly as (
    select
        year,
        month,
        make_date(year, month, 1) as reporting_month,
        market_key,
        region,
        subregion,
        country,
        {{ normalized_country('country') }} as country_label,
        is_other,
        arrivals_by_air,
        arrivals_by_sea,
        total_arrivals,
        previous_year_arrivals,
        yoy_change_pct as published_yoy_change_pct,
        ytd_arrivals as published_ytd_arrivals,
        previous_year_ytd_arrivals as published_previous_year_ytd_arrivals,
        ytd_change_pct as published_ytd_change_pct,
        source_country_name,
        source_file,
        source_page,
        source_csv,
        loaded_at
    from {{ source('staging', 'tourism_arrivals') }}
), cumulative as (
    select
        monthly.*,
        count(*) over ytd_window as months_observed_ytd,
        count(previous_year_arrivals) over ytd_window as prior_months_observed_ytd,
        sum(total_arrivals) over ytd_window as current_arrivals_to_date,
        sum(previous_year_arrivals) over ytd_window as prior_arrivals_to_date
    from monthly
    window ytd_window as (
        partition by year, market_key order by month rows between unbounded preceding and current row
    )
), calculated as (
    select
        cumulative.*,
        case when months_observed_ytd = month then current_arrivals_to_date end as calculated_ytd_arrivals,
        case when prior_months_observed_ytd = month then prior_arrivals_to_date end as calculated_previous_year_ytd_arrivals
    from cumulative
)
select
    year, month, reporting_month, market_key, region, subregion, country, is_other,
    case when is_other then 'unspecified' else {{ country_identity('country_label') }} end as country_identity,
    arrivals_by_air, arrivals_by_sea, total_arrivals, previous_year_arrivals,
    published_yoy_change_pct, published_ytd_arrivals, published_previous_year_ytd_arrivals, published_ytd_change_pct,
    {{ growth_pct('total_arrivals', 'previous_year_arrivals') }} as calculated_yoy_change_pct,
    months_observed_ytd, prior_months_observed_ytd, calculated_ytd_arrivals, calculated_previous_year_ytd_arrivals,
    {{ growth_pct('calculated_ytd_arrivals', 'calculated_previous_year_ytd_arrivals') }} as calculated_ytd_change_pct,
    source_country_name, source_file, source_page, source_csv, loaded_at
from calculated
