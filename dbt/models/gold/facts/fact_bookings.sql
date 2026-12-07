select
    bookings.booking_id,
    booked.date_key as booking_date_key,
    check_in.date_key as check_in_date_key,
    check_out.date_key as check_out_date_key,
    hotels.hotel_key,
    locations.location_key,
    countries.country_key,
    bookings.booking_date,
    bookings.check_in_date,
    bookings.check_out_date,
    bookings.hotel_id,
    bookings.location_id,
    bookings.country,
    bookings.room_type,
    bookings.booking_channel,
    bookings.guests,
    bookings.rooms,
    bookings.nights,
    bookings.nightly_rate_usd,
    bookings.quoted_amount_usd,
    bookings.booking_status,
    bookings.payment_status,
    bookings.is_cancelled,
    bookings.is_completed,
    bookings.is_no_show,
    bookings.booked_room_nights,
    bookings.completed_room_nights,
    bookings.realized_revenue_usd,
    bookings.is_synthetic,
    bookings.source_file,
    bookings.loaded_at
from {{ ref('stg_bookings') }} as bookings
left join {{ ref('dim_date') }} as booked on booked.calendar_date = bookings.booking_date
left join {{ ref('dim_date') }} as check_in on check_in.calendar_date = bookings.check_in_date
left join {{ ref('dim_date') }} as check_out on check_out.calendar_date = bookings.check_out_date
left join {{ ref('dim_location') }} as locations using (location_id)
left join {{ ref('dim_hotel') }} as hotels using (hotel_id)
left join {{ ref('dim_country') }} as countries using (country_identity)
