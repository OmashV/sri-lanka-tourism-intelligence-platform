with unknown as (
    select count(*) filter (where is_unknown) as unknown_count
    from {{ ref('dim_country') }}
), incorrectly_named as (
    select country_key
    from {{ ref('dim_country') }}
    where lower(btrim(country_name)) = 'others'
        or is_unknown is distinct from (country_identity = 'unspecified')
        or (is_unknown and country_name is distinct from 'Unspecified')
), incorrect_markets as (
    select market_key
    from {{ ref('dim_market') }} as markets
    left join {{ ref('dim_country') }} as countries using (country_key)
    where countries.country_identity is distinct from
        case when markets.is_other then 'unspecified' else {{ country_identity(normalized_country('markets.market_name')) }} end
), incorrect_bookings as (
    select booking_id
    from {{ ref('fact_bookings') }} as bookings
    left join {{ ref('dim_country') }} as countries using (country_key)
    where countries.country_identity is distinct from {{ country_identity(normalized_country('bookings.country')) }}
)
select 'unknown_country_count' as rule, unknown_count::text as reference from unknown where unknown_count <> 1
union all
select 'country_name', country_key from incorrectly_named
union all
select 'market_country', market_key from incorrect_markets
union all
select 'booking_country', booking_id from incorrect_bookings
