select
    location_id,
    weather_date,
    {{ temperature_c('temperature_2m_max', 'temperature_2m_max_unit') }} as temperature_max_c,
    {{ temperature_c('temperature_2m_min', 'temperature_2m_min_unit') }} as temperature_min_c,
    {{ precipitation_mm('precipitation_sum', 'precipitation_sum_unit') }} as precipitation_mm,
    temperature_2m_max,
    temperature_2m_min,
    precipitation_sum,
    temperature_2m_max_unit,
    temperature_2m_min_unit,
    precipitation_sum_unit,
    time_unit,
    source_timezone,
    source_file,
    loaded_at
from {{ source('staging', 'weather_daily') }}
