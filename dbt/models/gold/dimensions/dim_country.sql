with labels as (
    select country_identity, country
    from {{ ref('stg_tourism_arrivals') }}
    where not is_other
    union all
    select country_identity, country from {{ ref('stg_bookings') }}
    union all
    select 'unspecified', 'Unspecified'
)
select
    {{ dimensional_key(['country_identity']) }} as country_key,
    country_identity,
    case when country_identity = 'unspecified' then 'Unspecified' else min(country collate "C") end as country_name,
    country_identity = 'unspecified' as is_unknown
from labels
group by country_identity
