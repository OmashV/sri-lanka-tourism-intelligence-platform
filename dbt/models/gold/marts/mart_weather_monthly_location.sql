select
    date_trunc('month', weather_date::timestamp)::date as month_start,
    location_key,
    count(*) as observation_days,
    count(temperature_max_c) as valid_max_temperature_days,
    count(temperature_min_c) as valid_min_temperature_days,
    count(precipitation_mm) as valid_precipitation_days,
    avg(temperature_max_c) as avg_daily_max_temperature_c,
    avg(temperature_min_c) as avg_daily_min_temperature_c,
    sum(precipitation_mm) as total_precipitation_mm
from {{ ref('fact_weather_daily') }}
group by 1, 2
