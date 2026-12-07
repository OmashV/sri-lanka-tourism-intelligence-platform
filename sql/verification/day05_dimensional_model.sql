BEGIN READ ONLY;

-- The shipped references describe the original 2025 load.
WITH reference(metric, expected, staged, gold) AS (
    VALUES
        ('weather facts', 1825::numeric,
            (SELECT count(*) FROM staging.weather_daily WHERE weather_date >= DATE '2025-01-01' AND weather_date < DATE '2026-01-01'),
            (SELECT count(*) FROM gold.fact_weather_daily WHERE weather_date >= DATE '2025-01-01' AND weather_date < DATE '2026-01-01')),
        ('tourism facts', 1032,
            (SELECT count(*) FROM staging.tourism_arrivals WHERE year = 2025),
            (SELECT count(*) FROM gold.fact_tourism_arrivals WHERE year = 2025)),
        ('tourism months', 12,
            (SELECT count(*) FROM staging.tourism_monthly_summary WHERE year = 2025),
            (SELECT count(*) FROM gold.mart_tourism_monthly WHERE year = 2025)),
        ('booking facts', 10000,
            (SELECT count(*) FROM staging.bookings WHERE check_in_date >= DATE '2025-01-01' AND check_in_date < DATE '2026-01-01'),
            (SELECT count(*) FROM gold.fact_bookings WHERE check_in_date >= DATE '2025-01-01' AND check_in_date < DATE '2026-01-01')),
        ('location dimension members', 5,
            (SELECT count(*) FROM silver.locations),
            (SELECT count(*) FROM gold.dim_location)),
        ('hotel dimension members', 25,
            (SELECT count(DISTINCT hotel_id) FROM staging.bookings),
            (SELECT count(*) FROM gold.dim_hotel)),
        ('current-year tourist arrivals', 2362521,
            (SELECT sum(total_arrivals) FROM staging.tourism_arrivals WHERE year = 2025),
            (SELECT sum(total_arrivals) FROM gold.mart_tourism_monthly WHERE year = 2025)),
        ('prior-year tourist arrivals', 2053465,
            (SELECT sum(previous_year_arrivals) FROM staging.tourism_arrivals WHERE year = 2025),
            (SELECT sum(previous_year_arrivals) FROM gold.mart_tourism_monthly WHERE year = 2025)),
        ('cancelled bookings', 914,
            (SELECT count(*) FROM staging.bookings WHERE check_in_date >= DATE '2025-01-01' AND check_in_date < DATE '2026-01-01' AND booking_status = 'cancelled'),
            (SELECT sum(cancellations) FROM gold.mart_booking_monthly_location WHERE month_start >= DATE '2025-01-01' AND month_start < DATE '2026-01-01')),
        ('completed bookings', 6243,
            (SELECT count(*) FROM staging.bookings WHERE check_in_date >= DATE '2025-01-01' AND check_in_date < DATE '2026-01-01' AND booking_status = 'completed'),
            (SELECT sum(completed_bookings) FROM gold.mart_booking_monthly_location WHERE month_start >= DATE '2025-01-01' AND month_start < DATE '2026-01-01')),
        ('simulated realized revenue USD', 10472291.47,
            (SELECT sum(total_amount_usd) FROM staging.bookings WHERE check_in_date >= DATE '2025-01-01' AND check_in_date < DATE '2026-01-01' AND booking_status = 'completed' AND payment_status = 'paid'),
            (SELECT sum(realized_revenue_usd) FROM gold.mart_booking_monthly_location WHERE month_start >= DATE '2025-01-01' AND month_start < DATE '2026-01-01'))
)
SELECT metric, expected, staged AS source_value, gold AS gold_value,
       staged IS NOT DISTINCT FROM expected AND gold IS NOT DISTINCT FROM expected AS matches_2025_reference
FROM reference
ORDER BY metric;

-- Reconcile each detail-derived national month against the separate PDF summary.
SELECT m.reporting_month, m.total_arrivals, s.summary_total_arrivals,
       m.previous_year_arrivals, s.summary_previous_year_arrivals,
       m.calculated_yoy_change_pct, s.published_summary_yoy_change_pct,
       m.calculated_ytd_arrivals, m.calculated_previous_year_ytd_arrivals, s.validation_status
FROM gold.mart_tourism_monthly AS m
JOIN silver.stg_tourism_monthly_summary AS s USING (year, month)
WHERE m.year = 2025
ORDER BY m.reporting_month;

-- The original 24 reviewed issues, including headers and regional subtotals.
SELECT s.reporting_month, issue_number, issue ->> 'rule' AS rule,
       issue -> 'observed' AS published, issue -> 'expected' AS calculated_or_expected,
       issue -> 'source_location' AS pdf_location, issue AS original_issue
FROM silver.stg_tourism_monthly_summary AS s
CROSS JOIN LATERAL json_array_elements(s.quality_report -> 'issues') WITH ORDINALITY AS entries(issue, issue_number)
WHERE s.year = 2025 AND issue ->> 'severity' = 'WARNING'
ORDER BY s.reporting_month, issue_number;

-- The additional year-end market discrepancies, even where they offset nationally.
SELECT comparison.arrival_year, markets.market_name, markets.region, markets.subregion, markets.is_other,
       comparison.published, comparison.calculated, comparison.published - comparison.calculated AS difference,
       f.source_file, f.source_page
FROM gold.fact_tourism_arrivals AS f
JOIN gold.dim_market AS markets USING (market_key)
CROSS JOIN LATERAL (VALUES
    (f.year, f.published_ytd_arrivals, f.calculated_ytd_arrivals),
    (f.year - 1, f.published_previous_year_ytd_arrivals, f.calculated_previous_year_ytd_arrivals)
) AS comparison(arrival_year, published, calculated)
WHERE f.year = 2025 AND f.month = 12
    AND comparison.published IS NOT NULL AND comparison.calculated IS NOT NULL
    AND comparison.published <> comparison.calculated
ORDER BY comparison.arrival_year, markets.market_name, markets.region, markets.subregion;

ROLLBACK;
