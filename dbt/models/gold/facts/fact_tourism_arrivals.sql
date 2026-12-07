select
    {{ dimensional_key(['arrivals.market_key', 'arrivals.year', 'arrivals.month']) }} as tourism_arrival_key,
    dates.date_key,
    markets.market_key,
    markets.country_key,
    arrivals.year,
    arrivals.month,
    arrivals.reporting_month,
    arrivals.arrivals_by_air,
    arrivals.arrivals_by_sea,
    arrivals.total_arrivals,
    arrivals.previous_year_arrivals,
    arrivals.published_yoy_change_pct,
    arrivals.published_ytd_arrivals,
    arrivals.published_previous_year_ytd_arrivals,
    arrivals.published_ytd_change_pct,
    arrivals.calculated_yoy_change_pct,
    arrivals.months_observed_ytd,
    arrivals.prior_months_observed_ytd,
    arrivals.calculated_ytd_arrivals,
    arrivals.calculated_previous_year_ytd_arrivals,
    arrivals.calculated_ytd_change_pct,
    arrivals.source_file,
    arrivals.source_page,
    arrivals.source_csv,
    arrivals.loaded_at
from {{ ref('stg_tourism_arrivals') }} as arrivals
left join {{ ref('dim_date') }} as dates on dates.calendar_date = arrivals.reporting_month
left join {{ ref('dim_market') }} as markets using (market_key)
