CREATE TABLE IF NOT EXISTS staging.weather_daily (
    location_id text NOT NULL,
    weather_date date NOT NULL,
    temperature_2m_max numeric,
    temperature_2m_min numeric,
    precipitation_sum numeric CHECK (precipitation_sum >= 0),
    temperature_2m_max_unit text NOT NULL,
    temperature_2m_min_unit text NOT NULL,
    precipitation_sum_unit text NOT NULL,
    time_unit text NOT NULL,
    source_timezone text NOT NULL,
    source_file text NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (location_id, weather_date)
);

CREATE TABLE IF NOT EXISTS staging.tourism_arrivals (
    year integer NOT NULL CHECK (year BETWEEN 1 AND 9999),
    month integer NOT NULL CHECK (month BETWEEN 1 AND 12),
    market_key text NOT NULL CHECK (market_key ~ '^[0-9a-f]{64}$'),
    region text NOT NULL,
    subregion text,
    country text NOT NULL,
    arrivals_by_air bigint NOT NULL CHECK (arrivals_by_air >= 0),
    arrivals_by_sea bigint NOT NULL CHECK (arrivals_by_sea >= 0),
    total_arrivals bigint NOT NULL CHECK (total_arrivals >= 0),
    previous_year_arrivals bigint CHECK (previous_year_arrivals >= 0),
    yoy_change_pct numeric,
    ytd_arrivals bigint CHECK (ytd_arrivals >= 0),
    previous_year_ytd_arrivals bigint CHECK (previous_year_ytd_arrivals >= 0),
    ytd_change_pct numeric,
    is_other boolean NOT NULL,
    source_country_name text NOT NULL,
    source_file text NOT NULL,
    source_page integer NOT NULL CHECK (source_page > 0),
    source_csv text NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (year, month, market_key),
    CHECK (arrivals_by_air + arrivals_by_sea = total_arrivals)
);

CREATE TABLE IF NOT EXISTS staging.tourism_monthly_summary (
    year integer NOT NULL CHECK (year BETWEEN 1 AND 9999),
    month integer NOT NULL CHECK (month BETWEEN 1 AND 12),
    arrivals_by_air bigint NOT NULL CHECK (arrivals_by_air >= 0),
    arrivals_by_sea bigint NOT NULL CHECK (arrivals_by_sea >= 0),
    total_arrivals bigint NOT NULL CHECK (total_arrivals >= 0),
    previous_year_arrivals bigint NOT NULL CHECK (previous_year_arrivals >= 0),
    yoy_change_pct numeric,
    ytd_arrivals bigint CHECK (ytd_arrivals >= 0),
    previous_year_ytd_arrivals bigint CHECK (previous_year_ytd_arrivals >= 0),
    ytd_change_pct numeric,
    ytd_derived_from_monthly boolean NOT NULL,
    summary_total_arrivals bigint NOT NULL CHECK (summary_total_arrivals >= 0),
    summary_previous_year_arrivals bigint NOT NULL CHECK (summary_previous_year_arrivals >= 0),
    summary_yoy_change_pct numeric,
    source_file text NOT NULL,
    source_page integer NOT NULL CHECK (source_page > 0),
    summary_source_page integer NOT NULL CHECK (summary_source_page > 0),
    validation_status text NOT NULL CHECK (validation_status IN ('PASS', 'WARNING')),
    source_csv text NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (year, month),
    CHECK (arrivals_by_air + arrivals_by_sea = total_arrivals),
    CHECK (total_arrivals = summary_total_arrivals),
    CHECK (previous_year_arrivals = summary_previous_year_arrivals)
);

CREATE TABLE IF NOT EXISTS staging.bookings (
    booking_id text PRIMARY KEY,
    booking_date date NOT NULL,
    check_in_date date NOT NULL,
    check_out_date date NOT NULL,
    destination text NOT NULL,
    hotel_id text NOT NULL,
    country text NOT NULL,
    room_type text NOT NULL,
    booking_channel text NOT NULL,
    guests integer NOT NULL CHECK (guests > 0),
    rooms integer NOT NULL CHECK (rooms > 0),
    nights integer NOT NULL CHECK (nights > 0),
    nightly_rate_usd numeric NOT NULL CHECK (nightly_rate_usd > 0 AND nightly_rate_usd < 'Infinity'::numeric),
    total_amount_usd numeric NOT NULL CHECK (total_amount_usd > 0 AND total_amount_usd < 'Infinity'::numeric),
    booking_status text NOT NULL,
    payment_status text NOT NULL,
    is_synthetic boolean NOT NULL CHECK (is_synthetic),
    source_file text NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (booking_date <= check_in_date AND check_in_date < check_out_date),
    CHECK (nights = check_out_date - check_in_date),
    CHECK (total_amount_usd = nights * nightly_rate_usd * rooms),
    CHECK ((booking_status, payment_status) IN (
        ('scheduled', 'not_due'), ('confirmed', 'pending'), ('checked_in', 'paid'),
        ('completed', 'paid'), ('cancelled', 'not_charged'), ('no_show', 'not_charged')
    ))
);

CREATE INDEX IF NOT EXISTS bookings_check_in_date_idx ON staging.bookings (check_in_date);
