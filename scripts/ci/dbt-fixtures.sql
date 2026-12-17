-- Synthetic 2096 data for the disposable dbt database only.
BEGIN;

INSERT INTO staging.weather_daily (
    location_id, weather_date, temperature_2m_max, temperature_2m_min, precipitation_sum,
    temperature_2m_max_unit, temperature_2m_min_unit, precipitation_sum_unit, time_unit,
    source_timezone, source_file, loaded_at
) VALUES
    ('colombo', '2096-01-01', 30, 20, 10, '°C', '°C', 'mm', 'iso8601', 'Asia/Colombo', 'ci/weather-a.json', '2096-03-01Z'),
    ('colombo', '2096-01-02', 86, 68, 1, '°F', '°F', 'inch', 'iso8601', 'Asia/Colombo', 'ci/weather-b.json', '2096-03-01Z');

INSERT INTO staging.tourism_arrivals (
    year, month, market_key, region, subregion, country, arrivals_by_air, arrivals_by_sea,
    total_arrivals, previous_year_arrivals, is_other, source_country_name, source_file,
    source_page, source_csv, loaded_at
)
SELECT 2096, month, encode(sha256(convert_to(market, 'UTF8')), 'hex'), 'Asia & Pacific',
       'South Asia', market, air, sea, air + sea, prior, market = 'Others', market,
       'ci/report.pdf', 1, 'ci/country_arrivals.csv', '2096-03-01Z'::timestamptz
FROM (VALUES (1, 'India', 96, 4, 80), (1, 'Others', 19, 1, 15),
             (2, 'India', 115, 5, 100), (2, 'Others', 28, 2, 20)) AS fixture(month, market, air, sea, prior);

INSERT INTO staging.tourism_monthly_summary (
    year, month, arrivals_by_air, arrivals_by_sea, total_arrivals, previous_year_arrivals,
    ytd_arrivals, previous_year_ytd_arrivals, ytd_derived_from_monthly, summary_total_arrivals,
    summary_previous_year_arrivals, source_file, source_page, summary_source_page, validation_status,
    source_csv, loaded_at
) VALUES
    (2096, 1, 115, 5, 120, 95, 120, 95, true, 120, 95, 'ci/report.pdf', 1, 2, 'PASS', 'ci/monthly_summary.csv', '2096-03-01Z'),
    (2096, 2, 143, 7, 150, 120, 270, 215, false, 150, 120, 'ci/report.pdf', 1, 2, 'WARNING', 'ci/monthly_summary.csv', '2096-03-01Z');

INSERT INTO audit.pipeline_runs (run_id, dataset_selection, reporting_year, started_at, completed_at, status)
VALUES ('00000000-0000-4000-8000-000000002096', 'tourism', 2096, '2096-03-01Z', '2096-03-01Z', 'SUCCESS');

INSERT INTO audit.data_quality_reports (
    run_id, year, month, validation_status, source_file, source_sha256, document, loaded_at
) VALUES
    ('00000000-0000-4000-8000-000000002096', 2096, 1, 'PASS', 'ci/jan.json', repeat('a', 64),
     '{"status":"PASS","issues":[]}', '2096-03-01Z'),
    ('00000000-0000-4000-8000-000000002096', 2096, 2, 'WARNING', 'ci/feb.json', repeat('b', 64),
     '{"status":"WARNING","issues":[{"severity":"WARNING","message":"Synthetic fixture warning"}]}', '2096-03-01Z');

INSERT INTO staging.bookings (
    booking_id, booking_date, check_in_date, check_out_date, destination, hotel_id, country,
    room_type, booking_channel, guests, rooms, nights, nightly_rate_usd, total_amount_usd,
    booking_status, payment_status, is_synthetic, source_file, loaded_at
) VALUES
    ('CI-2096-001', '2096-01-01', '2096-01-10', '2096-01-12', 'colombo', 'ci-hotel-1', 'India',
     'standard', 'direct', 2, 2, 2, 50, 200, 'completed', 'paid', true, 'ci/bookings.csv', '2096-03-01Z'),
    ('CI-2096-002', '2096-01-03', '2096-01-11', '2096-01-12', 'colombo', 'ci-hotel-1', 'Unspecified',
     'standard', 'direct', 1, 1, 1, 75, 75, 'cancelled', 'not_charged', true, 'ci/bookings.csv', '2096-03-01Z');

COMMIT;
