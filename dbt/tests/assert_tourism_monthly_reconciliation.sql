{% set measures = ['year', 'month', 'arrivals_by_air', 'arrivals_by_sea', 'total_arrivals', 'previous_year_arrivals'] %}
{% set lineage = ['ytd_derived_from_monthly', 'summary_total_arrivals', 'summary_previous_year_arrivals',
    'source_file', 'source_page', 'summary_source_page', 'validation_status', 'source_csv', 'loaded_at'] %}

with source_to_silver as (
    {{ row_parity(source('staging', 'tourism_monthly_summary'), ref('stg_tourism_monthly_summary'),
        measures + lineage + ['yoy_change_pct', 'ytd_arrivals', 'previous_year_ytd_arrivals', 'ytd_change_pct', 'summary_yoy_change_pct'],
        measures + lineage + ['published_yoy_change_pct', 'published_ytd_arrivals', 'published_previous_year_ytd_arrivals',
            'published_ytd_change_pct', 'published_summary_yoy_change_pct']) }}
), mismatched_counts as (
    select year, month
    from {{ ref('mart_tourism_monthly') }} as detail
    full outer join {{ ref('stg_tourism_monthly_summary') }} as summary using (year, month)
    where detail.total_arrivals is distinct from summary.total_arrivals
        or detail.total_arrivals is distinct from summary.summary_total_arrivals
        or detail.arrivals_by_air is distinct from summary.arrivals_by_air
        or detail.arrivals_by_sea is distinct from summary.arrivals_by_sea
        or (detail.previous_year_arrivals is not null and (
            detail.previous_year_arrivals is distinct from summary.previous_year_arrivals
            or detail.previous_year_arrivals is distinct from summary.summary_previous_year_arrivals
        ))
), invalid_reports as (
    select year, month, validation_status, quality_report_run_id
    from {{ ref('stg_tourism_monthly_summary') }}
    where quality_report is null
        or quality_report ->> 'status' is distinct from validation_status
        or case when json_typeof(quality_report -> 'issues') = 'array' then
            (validation_status = 'WARNING') <> (json_array_length(quality_report -> 'issues') > 0)
            or exists (
                select 1 from json_array_elements(quality_report -> 'issues') as issue
                where issue ->> 'severity' is distinct from 'WARNING'
            )
            else true
        end
)
select 'summary_source_to_silver' as rule, to_jsonb(difference) as record from source_to_silver as difference
union all
select 'summary_monthly_totals', to_jsonb(mismatched_counts) from mismatched_counts
union all
select 'summary_quality_report', to_jsonb(invalid_reports) from invalid_reports
