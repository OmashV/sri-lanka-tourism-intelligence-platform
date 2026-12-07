with hotels as (
    select
        hotel_id,
        case when count(distinct location_id) = 1 then min(location_id) end as location_id,
        bool_and(is_synthetic) as is_synthetic
    from {{ ref('stg_bookings') }}
    group by hotel_id
)
select
    {{ dimensional_key(['hotels.hotel_id']) }} as hotel_key,
    hotels.hotel_id,
    locations.location_key,
    hotels.is_synthetic
from hotels
left join {{ ref('dim_location') }} as locations using (location_id)
