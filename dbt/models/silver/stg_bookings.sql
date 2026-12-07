with normalized as (
    select
        booking_id, booking_date, check_in_date, check_out_date,
        destination as location_id,
        hotel_id, country,
        {{ normalized_country('country') }} as country_label,
        room_type, booking_channel, guests, rooms, nights, nightly_rate_usd, total_amount_usd,
        lower(btrim(booking_status)) as booking_status,
        lower(btrim(payment_status)) as payment_status,
        is_synthetic, source_file, loaded_at
    from {{ source('staging', 'bookings') }}
), classified as (
    select
        normalized.*,
        booking_status = 'cancelled' as is_cancelled,
        booking_status = 'completed' as is_completed,
        booking_status = 'no_show' as is_no_show,
        nights::bigint * rooms as booked_room_nights
    from normalized
)
select
    booking_id, booking_date, check_in_date, check_out_date, location_id, hotel_id, country,
    {{ country_identity('country_label') }} as country_identity,
    room_type, booking_channel, guests, rooms, nights, nightly_rate_usd,
    total_amount_usd as quoted_amount_usd,
    booking_status, payment_status, is_cancelled, is_completed, is_no_show, booked_room_nights,
    case when is_completed then booked_room_nights else 0 end as completed_room_nights,
    case when is_completed and payment_status = 'paid' then total_amount_usd else 0 end as realized_revenue_usd,
    is_synthetic, source_file, loaded_at
from classified
