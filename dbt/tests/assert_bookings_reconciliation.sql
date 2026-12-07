{% set booking_columns = ['booking_id', 'booking_date', 'check_in_date', 'check_out_date'] %}
{% set measures = ['hotel_id', 'country', 'room_type', 'booking_channel', 'guests', 'rooms', 'nights', 'nightly_rate_usd'] %}
{% set lineage = ['is_synthetic', 'source_file', 'loaded_at'] %}

with source_to_silver as (
    {{ row_parity(source('staging', 'bookings'), ref('stg_bookings'),
        booking_columns + ['destination'] + measures + lineage + ['total_amount_usd',
            'lower(btrim(booking_status)) as booking_status', 'lower(btrim(payment_status)) as payment_status'],
        booking_columns + ['location_id'] + measures + lineage + ['quoted_amount_usd', 'booking_status', 'payment_status']) }}
), silver_to_gold as (
    {{ row_parity(ref('stg_bookings'), ref('fact_bookings'), booking_columns + ['location_id'] + measures + lineage + [
        'quoted_amount_usd', 'booking_status', 'payment_status', 'is_cancelled', 'is_completed', 'is_no_show',
        'booked_room_nights', 'completed_room_nights', 'realized_revenue_usd']) }}
)
select 'booking_source_to_silver' as rule, to_jsonb(difference) as record from source_to_silver as difference
union all
select 'booking_silver_to_gold', to_jsonb(difference) from silver_to_gold as difference
