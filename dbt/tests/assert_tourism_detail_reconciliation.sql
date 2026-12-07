{% set measures = ['year', 'month', 'market_key', 'arrivals_by_air', 'arrivals_by_sea', 'total_arrivals', 'previous_year_arrivals'] %}
{% set published = ['published_yoy_change_pct', 'published_ytd_arrivals', 'published_previous_year_ytd_arrivals', 'published_ytd_change_pct'] %}
{% set lineage = ['source_file', 'source_page', 'source_csv', 'loaded_at'] %}
{% set identity = ['country', 'is_other', 'region', 'subregion', 'source_country_name'] %}

with source_to_silver as (
    {{ row_parity(source('staging', 'tourism_arrivals'), ref('stg_tourism_arrivals'),
        measures + ['yoy_change_pct', 'ytd_arrivals', 'previous_year_ytd_arrivals', 'ytd_change_pct'] + lineage + identity,
        measures + published + lineage + identity) }}
), silver_to_gold as (
    {{ row_parity(ref('stg_tourism_arrivals'), ref('fact_tourism_arrivals'), measures + published + lineage + [
        'reporting_month', 'calculated_yoy_change_pct', 'months_observed_ytd', 'prior_months_observed_ytd',
        'calculated_ytd_arrivals', 'calculated_previous_year_ytd_arrivals', 'calculated_ytd_change_pct']) }}
), invalid_metrics as (
    select year, month, market_key
    from {{ ref('fact_tourism_arrivals') }}
    where arrivals_by_air < 0 or arrivals_by_sea < 0 or total_arrivals < 0 or previous_year_arrivals < 0
        or total_arrivals is distinct from arrivals_by_air + arrivals_by_sea
        or reporting_month is distinct from make_date(year, month, 1)
        or (calculated_yoy_change_pct is null) <> (previous_year_arrivals is null or previous_year_arrivals = 0)
        or (calculated_ytd_arrivals is null) <> (months_observed_ytd <> month)
        or (calculated_previous_year_ytd_arrivals is null) <> (prior_months_observed_ytd <> month)
        or (calculated_ytd_change_pct is null) <> (
            calculated_ytd_arrivals is null or calculated_previous_year_ytd_arrivals is null or calculated_previous_year_ytd_arrivals = 0
        )
)
select 'tourism_source_to_silver' as rule, to_jsonb(difference) as record from source_to_silver as difference
union all
select 'tourism_silver_to_gold', to_jsonb(difference) from silver_to_gold as difference
union all
select 'tourism_metrics', to_jsonb(invalid_metrics) from invalid_metrics
