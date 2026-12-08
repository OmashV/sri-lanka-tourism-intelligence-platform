-- Reconcile the requested year in a read-only transaction. Only frozen 2025 replay sets check_reference.
WITH
staged_weather AS (
    SELECT location_id, weather_date FROM staging.weather_daily
    WHERE weather_date BETWEEN :first_day AND :last_day
), weather AS (
    SELECT * FROM gold.fact_weather_daily WHERE weather_date BETWEEN :first_day AND :last_day
), staged_tourism AS (
    SELECT market_key, month, total_arrivals, previous_year_arrivals
    FROM staging.tourism_arrivals WHERE year = :year
), tourism AS (
    SELECT * FROM gold.fact_tourism_arrivals WHERE year = :year
), summaries AS (
    SELECT month, total_arrivals, previous_year_arrivals, summary_total_arrivals, summary_previous_year_arrivals
    FROM staging.tourism_monthly_summary WHERE year = :year
), national_mart AS (
    SELECT month, total_arrivals, previous_year_arrivals FROM gold.mart_tourism_monthly WHERE year = :year
), staged_bookings AS (
    SELECT * FROM staging.bookings WHERE check_in_date BETWEEN :first_day AND :last_day
), bookings AS (
    SELECT * FROM gold.fact_bookings WHERE check_in_date BETWEEN :first_day AND :last_day
), booking_mart AS (
    SELECT * FROM gold.mart_booking_monthly_location WHERE month_start BETWEEN :first_day AND :last_day
), monthly_detail AS (
    SELECT month, sum(total_arrivals) AS total_arrivals,
           CASE WHEN count(previous_year_arrivals) = count(*) THEN sum(previous_year_arrivals) END AS previous_year_arrivals
    FROM tourism GROUP BY month
), grain_differences AS (
    SELECT count(*) AS weather FROM (
        (SELECT * FROM staged_weather EXCEPT ALL SELECT location_id, weather_date FROM weather)
        UNION ALL
        (SELECT location_id, weather_date FROM weather EXCEPT ALL SELECT * FROM staged_weather)
    ) AS weather_grain
), tourism_differences AS (
    SELECT count(*) AS n FROM (
        (SELECT * FROM staged_tourism EXCEPT ALL SELECT market_key, month, total_arrivals, previous_year_arrivals FROM tourism)
        UNION ALL
        (SELECT market_key, month, total_arrivals, previous_year_arrivals FROM tourism EXCEPT ALL SELECT * FROM staged_tourism)
    ) AS tourism_rows
), booking_differences AS (
    SELECT count(*) AS n FROM (
        (SELECT booking_id, hotel_id, destination, booking_status, payment_status, total_amount_usd FROM staged_bookings
         EXCEPT ALL SELECT booking_id, hotel_id, location_id, booking_status, payment_status, quoted_amount_usd FROM bookings)
        UNION ALL
        (SELECT booking_id, hotel_id, location_id, booking_status, payment_status, quoted_amount_usd FROM bookings
         EXCEPT ALL SELECT booking_id, hotel_id, destination, booking_status, payment_status, total_amount_usd FROM staged_bookings)
    ) AS booking_rows
), booking_metrics AS (
    SELECT
        count(*) FILTER (WHERE booking_status = 'cancelled') AS cancellations,
        count(*) FILTER (WHERE booking_status = 'completed') AS completed,
        coalesce(sum(total_amount_usd) FILTER (WHERE booking_status = 'completed' AND payment_status = 'paid'), 0) AS revenue
    FROM staged_bookings
), booking_mart_metrics AS (
    SELECT coalesce(sum(total_bookings), 0) AS bookings,
           coalesce(sum(cancellations), 0) AS cancellations, coalesce(sum(completed_bookings), 0) AS completed,
           coalesce(sum(realized_revenue_usd), 0) AS revenue
    FROM booking_mart
), metrics(metric, staged, gold, required, reference_2025) AS (
    VALUES
        ('weather rows', (SELECT count(*) FROM staged_weather), (SELECT count(*) FROM weather), CAST(:weather_count AS integer), 1825),
        ('tourism rows', (SELECT count(*) FROM staged_tourism), (SELECT count(*) FROM tourism), NULL, 1032),
        ('tourism monthly summaries', (SELECT count(*) FROM summaries), (SELECT count(*) FROM national_mart), 12, 12),
        ('bookings', (SELECT count(*) FROM staged_bookings), (SELECT count(*) FROM bookings), NULL, 10000),
        ('configured locations', CAST(:location_count AS integer), (SELECT count(*) FROM gold.dim_location), CAST(:location_count AS integer), 5),
        ('hotels used in the reporting year', (SELECT count(DISTINCT hotel_id) FROM staged_bookings),
            (SELECT count(DISTINCT h.hotel_key) FROM bookings b JOIN gold.dim_hotel h USING (hotel_key)), NULL, 25),
        ('current-year arrivals', (SELECT sum(total_arrivals) FROM staged_tourism), (SELECT sum(total_arrivals) FROM tourism), NULL, 2362521),
        ('prior-year arrivals', (SELECT sum(previous_year_arrivals) FROM staged_tourism), (SELECT sum(previous_year_arrivals) FROM tourism), NULL, 2053465),
        ('cancellations', (SELECT cancellations FROM booking_metrics), (SELECT count(*) FROM bookings WHERE is_cancelled), NULL, 914),
        ('completed bookings', (SELECT completed FROM booking_metrics), (SELECT count(*) FROM bookings WHERE is_completed), NULL, 6243),
        ('realized revenue USD', (SELECT revenue FROM booking_metrics), (SELECT coalesce(sum(realized_revenue_usd), 0) FROM bookings), NULL, 10472291.47),
        ('booking mart rows represented', (SELECT count(*) FROM bookings), (SELECT bookings FROM booking_mart_metrics), NULL, NULL),
        ('booking mart cancellations', (SELECT cancellations FROM booking_metrics), (SELECT cancellations FROM booking_mart_metrics), NULL, NULL),
        ('booking mart completions', (SELECT completed FROM booking_metrics), (SELECT completed FROM booking_mart_metrics), NULL, NULL),
        ('booking mart realized revenue USD', (SELECT revenue FROM booking_metrics), (SELECT revenue FROM booking_mart_metrics), NULL, NULL),
        ('weather grain differences', 0, (SELECT weather FROM grain_differences), 0, NULL),
        ('tourism detail differences', 0, (SELECT n FROM tourism_differences), 0, NULL),
        ('booking row differences', 0, (SELECT n FROM booking_differences), 0, NULL),
        ('missing or unexpected location IDs', 0,
            (SELECT count(*) FROM gold.dim_location d FULL JOIN unnest(CAST(:location_ids AS text[])) l(location_id) USING (location_id)
             WHERE d.location_id IS NULL OR l.location_id IS NULL), 0, NULL),
        ('weather location-day coverage differences', 0,
            (SELECT count(*) FROM staged_weather w
             FULL JOIN (
                 SELECT location_id, day::date AS weather_date
                 FROM unnest(CAST(:location_ids AS text[])) AS l(location_id)
                 CROSS JOIN generate_series(CAST(:first_day AS date)::timestamp, CAST(:last_day AS date)::timestamp, interval '1 day') AS d(day)
             ) AS expected_days USING (location_id, weather_date)
             WHERE w.location_id IS NULL OR expected_days.location_id IS NULL), 0, NULL),
        ('tourism monthly reconciliation differences', 0,
            (SELECT count(*) FROM summaries s FULL JOIN monthly_detail t USING (month) FULL JOIN national_mart m USING (month)
             WHERE t.month IS NULL OR s.month IS NULL OR m.month IS NULL
                OR t.total_arrivals IS DISTINCT FROM s.total_arrivals OR t.total_arrivals IS DISTINCT FROM s.summary_total_arrivals
                OR t.total_arrivals IS DISTINCT FROM m.total_arrivals OR t.previous_year_arrivals IS DISTINCT FROM m.previous_year_arrivals
                OR (t.previous_year_arrivals IS NOT NULL AND (t.previous_year_arrivals IS DISTINCT FROM s.previous_year_arrivals
                    OR t.previous_year_arrivals IS DISTINCT FROM s.summary_previous_year_arrivals))), 0, NULL),
        ('weather dimension mismatches', 0,
            (SELECT count(*) FROM weather f LEFT JOIN gold.dim_date d USING (date_key) LEFT JOIN gold.dim_location l USING (location_key)
             WHERE d.calendar_date IS DISTINCT FROM f.weather_date OR l.location_id IS DISTINCT FROM f.location_id), 0, NULL),
        ('tourism dimension mismatches', 0,
            (SELECT count(*) FROM tourism f LEFT JOIN gold.dim_date d USING (date_key)
             LEFT JOIN gold.dim_market m USING (market_key) LEFT JOIN gold.dim_country c ON c.country_key = f.country_key
             WHERE d.calendar_date IS DISTINCT FROM make_date(f.year, f.month, 1) OR m.market_key IS NULL OR c.country_key IS NULL
                OR f.country_key IS DISTINCT FROM m.country_key), 0, NULL),
        ('booking dimension mismatches', 0,
            (SELECT count(*) FROM bookings f LEFT JOIN gold.dim_hotel h USING (hotel_key) LEFT JOIN gold.dim_location l ON l.location_key = f.location_key
             LEFT JOIN gold.dim_country c USING (country_key) LEFT JOIN gold.dim_date b ON b.date_key = f.booking_date_key
             LEFT JOIN gold.dim_date i ON i.date_key = f.check_in_date_key LEFT JOIN gold.dim_date o ON o.date_key = f.check_out_date_key
             WHERE h.hotel_id IS DISTINCT FROM f.hotel_id OR h.location_key IS DISTINCT FROM f.location_key
                OR l.location_id IS DISTINCT FROM f.location_id OR c.country_key IS NULL OR b.calendar_date IS DISTINCT FROM f.booking_date
                OR i.calendar_date IS DISTINCT FROM f.check_in_date OR o.calendar_date IS DISTINCT FROM f.check_out_date), 0, NULL),
        ('empty required datasets', 0,
            (CASE WHEN NOT EXISTS (SELECT 1 FROM staged_tourism) OR NOT EXISTS (SELECT 1 FROM staged_bookings) THEN 1 ELSE 0 END), 0, NULL)
)
SELECT metric, staged, gold,
       coalesce(CASE WHEN :check_reference THEN reference_2025 END, required) AS expected,
       staged IS NOT DISTINCT FROM gold
           AND (required IS NULL OR gold IS NOT DISTINCT FROM required)
           AND (NOT :check_reference OR reference_2025 IS NULL OR gold IS NOT DISTINCT FROM reference_2025) AS passed
FROM metrics ORDER BY metric
