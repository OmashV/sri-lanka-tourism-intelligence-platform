DO $$ BEGIN
    IF (SELECT count(*) FROM gold.dim_location) <> 5
        OR (SELECT count(*) FROM gold.dim_date) <> 366
        OR (SELECT min(calendar_date) FROM gold.dim_date) IS DISTINCT FROM date '2096-01-01'
        OR (SELECT count(*) FROM gold.fact_tourism_arrivals) <> 4
        OR (SELECT array_agg(total_arrivals ORDER BY month) FROM gold.mart_tourism_monthly)
            IS DISTINCT FROM ARRAY[120, 150]::numeric[]
        OR (SELECT calculated_ytd_arrivals FROM gold.mart_tourism_monthly WHERE year = 2096 AND month = 2)
            IS DISTINCT FROM 270
        OR (SELECT count(*) FROM gold.fact_weather_daily) <> 2
        OR (SELECT sum(total_precipitation_mm) FROM gold.mart_weather_monthly_location) IS DISTINCT FROM 35.4
        OR (SELECT avg(avg_daily_max_temperature_c) FROM gold.mart_weather_monthly_location) IS DISTINCT FROM 30
        OR (SELECT count(*) FROM gold.fact_bookings) <> 2
        OR (SELECT sum(quoted_amount_usd) FROM gold.fact_bookings) IS DISTINCT FROM 275
        OR (SELECT sum(realized_revenue_usd) FROM gold.mart_booking_monthly_location) IS DISTINCT FROM 200
        OR (SELECT sum(completed_room_nights) FROM gold.mart_booking_monthly_location) IS DISTINCT FROM 4
        OR (SELECT sum(cancellations) FROM gold.mart_booking_monthly_location) IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION 'Synthetic 2096 warehouse reconciliation failed';
    END IF;
END $$;

SELECT 'Synthetic 2096 dbt fixture reconciled' AS result;
