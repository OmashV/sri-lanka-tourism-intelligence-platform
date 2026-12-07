select booking_id
from {{ ref('fact_bookings') }} as b
left join {{ ref('dim_hotel') }} as h using (hotel_key)
where b.booking_date < date '0001-01-01' or b.check_out_date > date '9999-12-31'
    or b.booking_date > b.check_in_date or b.check_out_date <= b.check_in_date
    or b.nights is distinct from b.check_out_date - b.check_in_date
    or b.guests <= 0 or b.rooms <= 0 or b.nights <= 0
    or b.nightly_rate_usd <= 0 or b.nightly_rate_usd >= 'Infinity'::numeric
    or b.quoted_amount_usd is distinct from b.nights::bigint * b.rooms * b.nightly_rate_usd
    or b.booked_room_nights is distinct from b.nights::bigint * b.rooms
    or (b.booking_status, b.payment_status) not in (
        ('scheduled', 'not_due'), ('confirmed', 'pending'), ('checked_in', 'paid'),
        ('completed', 'paid'), ('cancelled', 'not_charged'), ('no_show', 'not_charged')
    )
    or b.is_cancelled is distinct from (b.booking_status = 'cancelled')
    or b.is_completed is distinct from (b.booking_status = 'completed')
    or b.is_no_show is distinct from (b.booking_status = 'no_show')
    or b.completed_room_nights is distinct from case when b.booking_status = 'completed' then b.nights::bigint * b.rooms else 0 end
    or b.realized_revenue_usd is distinct from case when (b.booking_status, b.payment_status) = ('completed', 'paid') then b.quoted_amount_usd else 0 end
    or b.is_synthetic is distinct from true
    or h.is_synthetic is distinct from true
    or b.location_key is distinct from h.location_key
