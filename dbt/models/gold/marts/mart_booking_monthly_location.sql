with monthly as (
    select
        date_trunc('month', check_in_date::timestamp)::date as month_start,
        location_key,
        count(*) as total_bookings,
        count(*) filter (where is_completed) as completed_bookings,
        count(*) filter (where is_cancelled) as cancellations,
        count(*) filter (where is_no_show) as no_shows,
        sum(realized_revenue_usd) as realized_revenue_usd,
        sum(completed_room_nights) as completed_room_nights
    from {{ ref('fact_bookings') }}
    group by 1, 2
)
select
    monthly.*,
    cancellations::numeric / nullif(total_bookings, 0) as cancellation_rate,
    realized_revenue_usd / nullif(completed_bookings, 0) as avg_completed_booking_value_usd,
    realized_revenue_usd / nullif(completed_room_nights, 0) as adr_usd
from monthly
