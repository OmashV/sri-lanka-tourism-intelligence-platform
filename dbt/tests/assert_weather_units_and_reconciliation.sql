{% set source_columns = ['location_id', 'weather_date', 'temperature_2m_max', 'temperature_2m_min', 'precipitation_sum',
    'temperature_2m_max_unit', 'temperature_2m_min_unit', 'precipitation_sum_unit', 'time_unit', 'source_timezone', 'source_file', 'loaded_at'] %}
{% set fact_columns = ['location_id', 'weather_date', 'temperature_max_c', 'temperature_min_c', 'precipitation_mm', 'source_file', 'loaded_at'] %}

with source_to_silver as (
    {{ row_parity(source('staging', 'weather_daily'), ref('stg_weather_daily'), source_columns) }}
), silver_to_gold as (
    {{ row_parity(ref('stg_weather_daily'), ref('fact_weather_daily'), fact_columns) }}
), invalid_readings as (
    select location_id, weather_date, temperature_2m_max_unit, temperature_2m_min_unit, precipitation_sum_unit
    from {{ ref('stg_weather_daily') }}
    where lower(btrim(temperature_2m_max_unit)) not in ('°c', '°f')
        or lower(btrim(temperature_2m_min_unit)) not in ('°c', '°f')
        or lower(btrim(precipitation_sum_unit)) not in ('mm', 'cm', 'inch')
        or (temperature_max_c is null) <> (temperature_2m_max is null)
        or (temperature_min_c is null) <> (temperature_2m_min is null)
        or (precipitation_mm is null) <> (precipitation_sum is null)
        or precipitation_mm < 0
        or weather_date not between date '0001-01-01' and date '9999-12-31'
)
select 'weather_source_to_silver' as rule, to_jsonb(difference) as record from source_to_silver as difference
union all
select 'weather_silver_to_gold', to_jsonb(difference) from silver_to_gold as difference
union all
select 'weather_units_values_or_dates', to_jsonb(invalid_readings) from invalid_readings
