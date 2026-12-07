select
    {{ dimensional_key(['weather.location_id', 'weather.weather_date']) }} as weather_key,
    dates.date_key,
    locations.location_key,
    weather.location_id,
    weather.weather_date,
    weather.temperature_max_c,
    weather.temperature_min_c,
    weather.precipitation_mm,
    weather.source_file,
    weather.loaded_at
from {{ ref('stg_weather_daily') }} as weather
left join {{ ref('dim_date') }} as dates on dates.calendar_date = weather.weather_date
left join {{ ref('dim_location') }} as locations using (location_id)
