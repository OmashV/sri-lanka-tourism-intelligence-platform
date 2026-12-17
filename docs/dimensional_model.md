# Day 05 dimensional model

The dbt project reads the Day 04 `staging` tables and tourism quality reports in
`audit`. It publishes Silver views and Gold tables. Source row lineage travels
with each fact, including load timestamps, file paths, and PDF pages where
available. The location seed is exported deterministically from
[`config/locations.json`](../config/locations.json). See the [dbt quick start](quickstart.md#build-and-validate-dbt)
for build and seed synchronization commands.

## Star schemas

```mermaid
flowchart LR
    date[dim_date] --> weather[fact_weather_daily]
    location[dim_location] --> weather
    date --> arrivals[fact_tourism_arrivals]
    market[dim_market] --> arrivals
    country[dim_country] --> market
    country --> arrivals
    date -->|booked, check-in, check-out| bookings[fact_bookings]
    location --> bookings
    location --> hotel[dim_hotel]
    hotel --> bookings
    country --> bookings
```

| Fact | Grain | Silver source | Gold dependencies |
| --- | --- | --- | --- |
| `fact_weather_daily` | One location and observation date | `stg_weather_daily` from `staging.weather_daily` | `dim_date`, `dim_location` |
| `fact_tourism_arrivals` | One SLTDA market and reporting month | `stg_tourism_arrivals` from `staging.tourism_arrivals` | `dim_date`, `dim_market`, with `country_key` carried from `dim_market` |
| `fact_bookings` | One synthetic booking ID | `stg_bookings` from `staging.bookings` | `dim_date` in three roles, `dim_hotel`, `dim_location`, `dim_country` |

The facts use left joins on unique dimension lookup values. Tests check key
uniqueness, required relationships, source row preservation, and matching
measures. An unmapped dimension leaves a null key and fails a dbt test while
retaining the source row for diagnosis. Each mart aggregates one fact. The
tourism monthly mart also joins the published monthly summary at the same grain.

## Conformed dimensions and keys

| Dimension | Grain and dependency | Key |
| --- | --- | --- |
| `dim_date` | One calendar day. Bounds use all three booking date roles, daily weather dates, and months from the Silver tourism detail and summary. The series covers entire calendar years, including 2024 and 2026 when the 2025 bookings extend into those years. | `YYYYMMDD` integer. ISO weekday numbering runs from Monday 1 through Sunday 7. Saturday and Sunday are weekends. |
| `dim_location` | One configured destination reused by weather facts, booking facts, and hotels. The ID and coordinates come from the `locations` seed. The display label is derived from the ID. | Hash of the configured location ID. |
| `dim_country` | One normalized named country from tourism detail or bookings, plus one `Unspecified` member. Country identity uses Unicode normalization, whitespace normalization and lowercase. | Hash of the normalized country identity. |
| `dim_market` | One distinct SLTDA market identity from tourism detail. The latest observed label and geography serve as the display attributes for the identity. | The existing Day 04 hash of normalized region, subregion, and country. |
| `dim_hotel` | One synthetic hotel ID from bookings. Each hotel must have one location. | Hash of the existing synthetic hotel ID. |

`dimensional_key` hashes an ordered PostgreSQL JSON array, preserving value,
null, and field boundaries. Weather and tourism fact keys use their natural
grains. Booking IDs and market keys are already stable and are reused. Each
geographically distinct `Others` market keeps its market key and maps to the
`Unspecified` country member. Reports that require those buckets separately
can group using `dim_market`. Unspecified bookings use the same country member.

## Analytical marts

| Mart | Grain | Metric definitions |
| --- | --- | --- |
| `mart_tourism_monthly` | One national reporting month | Air, sea, total, and prior-year arrivals aggregate validated monthly market detail. YoY uses the matching prior month. Current and prior YTD are calculated from January through the report month. |
| `mart_tourism_country_annual` | One reporting year and country member | Sums available validated monthly detail by country, including an `Unspecified` group. `months_observed` and `has_complete_year` identify groups with all 12 months. Prior-year totals require a prior count on every included row. |
| `mart_booking_monthly_location` | One check-in month and destination | All bookings, completed bookings, cancellations, no-shows, completed room nights, and simulated realized revenue. Cancellation rate is cancellations divided by bookings. Average completed booking value divides realized revenue by completed bookings. ADR divides it by completed room nights. Ratios with zero denominators are null. |
| `mart_weather_monthly_location` | One month and destination | Counts observation days and available readings per measure. Daily maxima and minima are averaged independently. Precipitation sums valid daily totals. A measure stays null when all its observations are missing. |

Weather keeps original units in Silver. Celsius is preserved and Fahrenheit is
converted to Celsius. Millimetres are preserved, and centimetres and inches
are converted to millimetres. Unsupported units fail a dbt test even if the
associated reading is null. Legitimate null measurements remain null.

Booking quoted value is the original amount, including cancellations and
no-shows. Booked room nights are nights multiplied by rooms. Completed room
nights count completed stays only. Simulated realized revenue counts completed,
paid bookings only. All of a booking's measures go to its check-in month. These
are whole-reservation metrics for synthetic data, with national arrivals used
as simulation inputs. They support analyses of the simulation only.

## Tourism coverage and published values

Market and national current-year YTD require monthly coverage from January
through the selected month. Prior-year YTD additionally requires a prior-year
count for every month (and for every included market in a national aggregate).
Missing prior counts or zero denominators yield null growth where applicable.
The prior-year values come from the comparison columns of the selected year's
SLTDA reports. National reconciliation covers the aggregate of validated
markets and does not establish market-level YTD accuracy.

Published rates and cumulative values remain in named `published_` fields.
January uses the monthly columns in its extracted YTD fields because its PDF
has no separate YTD columns. Derived metrics use monthly counts, including
for annual and geographic aggregations. The model reconciles monthly detail
against both national published count sets. Prior-year monthly comparisons
require a prior count on every contributing market row. The read-only queries
show rate and YTD differences alongside the validated counts.

`stg_tourism_monthly_summary` joins the original audit report by month, status,
and the staging transaction timestamp. The `quality_report` JSON retains the
logged warning details, including regional subtotals and running headers. The read-only
[verification SQL](../sql/verification/day05_dimensional_model.sql) lists the
24 original warnings and compares the original December YTD values to monthly
sums. The 2025 [tourism audit](tourism_data_quality_audit.md) documents eight
market-level differences across the current and prior years.

## Verification

The schema tests cover primary keys, composite fact grains, required foreign
keys, and accepted statuses. Singular tests cover source-to-Silver and
Silver-to-Gold row parity with `EXCEPT ALL`, units, dates, booking amounts,
status pairs, country mapping, revenue, and national monthly reconciliation.
The [verification SQL](../sql/verification/day05_dimensional_model.sql) compares
the original 2025 source and Gold results for weather and booking facts, tourism
counts, locations, hotels, cancellations, completions, and realized revenue.
