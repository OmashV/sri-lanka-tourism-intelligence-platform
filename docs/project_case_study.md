# Case study

## Business problem and objectives

Sri Lanka Tourism Development Authority publishes tourism arrivals in monthly PDFs. Analysts need to compare national performance across months and quantify the contribution of source markets without manually rekeying each report. The project adds weather context for five destinations and demonstrates hotel booking analysis using a repeatable simulation.

Engineering objectives were to retain source provenance, detect discrepancies before loading, make reruns safe, and deliver both an analyst-facing semantic model and versioned data extracts. The [architecture diagram](../README.md#architecture) shows the two serving paths. Power BI reads Gold in PostgreSQL and downstream file consumers can read committed snapshots in local object storage.

## Challenges and design decisions

| Challenge | Solution and trade-off |
| --- | --- |
| PDF table fragments and inconsistent published figures | Page text locates the relevant tables. Geometry and glyph coordinates recover records when cells span columns. Monthly detail reconciles to both national totals, and original pages and reviewed warnings remain available. New PDF layouts may require parser changes. |
| Multiple grains in one analysis | PostgreSQL and dbt model weather by destination/day, tourism by market/month, and bookings by reservation. Shared date, market, country, hotel, and location dimensions support appropriate filters. National arrivals provide no basis for allocating visitors to a destination. |
| Reruns and partially available inputs | Completion markers gate ingestion. Partition fingerprints, transaction boundaries, and audit logs support reruns. Weather upserts supplied dates, tourism replaces one validated month, and bookings replace a validated check-in year with metadata. |
| Simulation without hotel operations data | A fixed seed and monthly SLTDA weights produce repeatable scenarios. Completed and paid bookings count toward simulated realized revenue. Check-in month owns the entire reservation, including cross-month stays. |
| Publication across multiple buckets | The publisher verifies source provenance and exports read-consistent Parquet, uses content-addressed keys, and writes the Gold manifest after verifying all referenced objects. Old or interrupted uploads may leave unreferenced keys in shared prefixes. |
| Reproducing the project without source PDFs | Small synthetic fixtures test the real migrations, dbt transformations, and warehouse-to-lake path. Separate original-report tests exercise PDF layouts and source totals when the reports are available. |

Airflow orchestrates replay or refresh with preflight checks before writes. A warehouse pool coordinates staging, dbt builds, and lake exports. Docker Compose separates warehouse and Airflow metadata services and exposes local endpoints. [Airflow DAGs and consistency](airflow_orchestration.md) · [Detailed dimensional model](dimensional_model.md)

## Measured results

| Measure | Recorded result |
| --- | ---: |
| SLTDA 2025 arrivals | 2,362,521 |
| SLTDA 2024 comparison | 2,053,465 |
| Year-over-year growth | 15.05% |
| Tourism detail rows | 1,032 |
| Reviewed source warnings / critical errors | 24 / 0 |
| Daily location weather records | 1,825 |
| Synthetic booking records | 10,000 |
| dbt models / data tests | 16 / 92 |
| Core line / combined coverage | 81.74% / 78.39% |
| Storage line / combined coverage | 77.98% / 73.66% |

Annual growth is calculated from the validated counts using `(2025 arrivals - 2024 arrivals) / 2024 arrivals`. Coverage figures are the recorded Day 09 measurements for two separately scoped suites. CI and Extended Integration passed in the reported hosted baseline. [SLTDA reports](https://www.sltda.gov.lk/en/monthly-tourist-arrivals-reports-2025) · [Quality audit](tourism_data_quality_audit.md) · [Warehouse checks](../sql/verification/day05_dimensional_model.sql) · [Coverage baseline](local_quality_checks.md#measured-baseline-on-15-december-2026) · [CI architecture](ci_cd_architecture.md)

## Scope and future work

Open-Meteo historical weather is gridded and covers five selected destinations here. Weather correlations are descriptive. The booking simulator provides scenarios with synthetic prices and statuses. Realized revenue and ADR describe those scenarios, with no measured occupancy, observed sales, or lodging performance. The pipeline preserves official arrivals provenance and provides no destination allocation for national SLTDA counts.

The stack and the S3-compatible SeaweedFS service run locally. Deployment validation would cover managed infrastructure, authentication, and monitoring. Further work could extend PDF layout coverage across reporting years and allocate synthetic stays by night if occupancy-style scenarios become a requirement.

## Data attribution

The monthly arrivals reports are published by the Sri Lanka Tourism Development Authority. Retrieve the PDFs from SLTDA and keep local copies and Bronze objects private unless separate redistribution permission is obtained. Weather uses Open-Meteo's Historical Weather API. Its data attribution terms use CC BY 4.0, and its free service has non-commercial access terms. The generated bookings are project simulation output. [SLTDA monthly arrivals](https://www.sltda.gov.lk/en/monthly-tourist-arrivals-reports-2025) · [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) · [Open-Meteo terms](https://open-meteo.com/en/terms)
