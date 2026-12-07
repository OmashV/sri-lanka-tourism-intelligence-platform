select
    s.year,
    s.month,
    make_date(s.year, s.month, 1) as reporting_month,
    s.arrivals_by_air,
    s.arrivals_by_sea,
    s.total_arrivals,
    s.previous_year_arrivals,
    s.yoy_change_pct as published_yoy_change_pct,
    s.ytd_arrivals as published_ytd_arrivals,
    s.previous_year_ytd_arrivals as published_previous_year_ytd_arrivals,
    s.ytd_change_pct as published_ytd_change_pct,
    s.ytd_derived_from_monthly,
    s.summary_total_arrivals,
    s.summary_previous_year_arrivals,
    s.summary_yoy_change_pct as published_summary_yoy_change_pct,
    s.source_file,
    s.source_page,
    s.summary_source_page,
    s.validation_status,
    s.source_csv,
    s.loaded_at,
    q.run_id as quality_report_run_id,
    q.source_file as quality_report_file,
    q.source_sha256 as quality_report_sha256,
    q.document as quality_report
from {{ source('staging', 'tourism_monthly_summary') }} as s
left join lateral (
    select run_id, source_file, source_sha256, document
    from {{ source('audit', 'data_quality_reports') }} as report
    where report.year = s.year and report.month = s.month
        and report.loaded_at = s.loaded_at and report.validation_status = s.validation_status
    order by report.run_id
    limit 1
) as q on true
