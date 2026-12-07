with invalid_calendar as (
    select min(calendar_date) as first_day, max(calendar_date) as last_day
    from {{ ref('dim_date') }}
    having count(*) <> max(calendar_date) - min(calendar_date) + 1
        or min(calendar_date) <> date_trunc('year', min(calendar_date)::timestamp)::date
        or max(calendar_date) <> (date_trunc('year', max(calendar_date)::timestamp) + interval '1 year' - interval '1 day')::date
), invalid_date_keys as (
    select date_key
    from {{ ref('dim_date') }}
    where calendar_date not between date '0001-01-01' and date '9999-12-31'
        or date_key is distinct from year * 10000 + month * 100 + extract(day from calendar_date)::integer
), invalid_locations as (
    select location_id
    from {{ ref('dim_location') }}
    where latitude is null or latitude not between -90 and 90
        or longitude is null or longitude not between -180 and 180
), invalid_hotels as (
    select hotel_id
    from {{ ref('stg_bookings') }}
    group by hotel_id
    having count(distinct location_id) <> 1 or count(location_id) <> count(*)
)
select 'calendar_coverage' as rule, concat_ws(' to ', first_day, last_day) as reference from invalid_calendar
union all
select 'date_key', date_key::text from invalid_date_keys
union all
select 'location_coordinates', location_id from invalid_locations
union all
select 'hotel_destination', hotel_id from invalid_hotels
