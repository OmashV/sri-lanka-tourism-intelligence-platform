with source_dates as (
    select weather_date as calendar_date from {{ ref('stg_weather_daily') }}
    union all
    select reporting_month from {{ ref('stg_tourism_arrivals') }}
    union all
    select reporting_month from {{ ref('stg_tourism_monthly_summary') }}
    union all
    select booking_dates.calendar_date
    from {{ ref('stg_bookings') }} as bookings
    cross join lateral (values (booking_date), (check_in_date), (check_out_date)) as booking_dates(calendar_date)
), bounds as (
    select
        date_trunc('year', min(calendar_date)::timestamp) as first_day,
        date_trunc('year', max(calendar_date)::timestamp) + interval '1 year' - interval '1 day' as last_day
    from source_dates
), calendar as (
    select day::date as calendar_date
    from bounds
    cross join lateral generate_series(first_day, last_day, interval '1 day') as days(day)
)
select
    to_char(calendar_date, 'YYYYMMDD')::integer as date_key,
    calendar_date,
    extract(year from calendar_date)::integer as year,
    extract(quarter from calendar_date)::integer as quarter,
    extract(month from calendar_date)::integer as month,
    to_char(calendar_date, 'FMMonth') as month_name,
    date_trunc('month', calendar_date::timestamp)::date as month_start,
    extract(isodow from calendar_date)::integer as day_of_week,
    extract(isodow from calendar_date) in (6, 7) as is_weekend
from calendar
