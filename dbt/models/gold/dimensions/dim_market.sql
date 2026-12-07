with markets as (
    select distinct on (market_key)
        market_key, region, subregion, country as market_name, is_other, country_identity
    from {{ ref('stg_tourism_arrivals') }}
    order by market_key, reporting_month desc
)
select
    markets.market_key, markets.region, markets.subregion, markets.market_name, markets.is_other, countries.country_key
from markets
left join {{ ref('dim_country') }} as countries using (country_identity)
