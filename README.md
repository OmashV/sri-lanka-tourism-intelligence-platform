# Sri Lanka Tourism Intelligence Platform

[![CI](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/ci.yml)
[![Extended Integration](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/integration.yml/badge.svg?branch=main&event=workflow_dispatch)](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/integration.yml)

A local data engineering and business intelligence platform that turns Sri Lanka's monthly tourist arrival reports, destination weather, and simulated hotel bookings into a tested PostgreSQL warehouse, versioned data lake snapshots, and a Power BI report.

## Business problem

Monthly PDF reports answer national tourism questions, but comparing source markets and explaining seasonality requires a consistent reporting model. The platform reconciles 2025 arrivals against 2024, lets analysts explore market mix and destination weather, and demonstrates hotel booking and revenue analysis with synthetic data.

| 2025 business snapshot | Result |
| --- | ---: |
| SLTDA national tourist arrivals | 2,362,521 |
| SLTDA 2024 comparison arrivals | 2,053,465 |
| Year-over-year growth | 15.05% |
| Detailed SLTDA country and market records | 1,032 |
| Daily destination weather records | 1,825 |
| Synthetic hotel bookings | 10,000 |

Sources and reconciliation are documented in the [SLTDA monthly reports](https://www.sltda.gov.lk/en/monthly-tourist-arrivals-reports-2025), [tourism data quality audit](docs/tourism_data_quality_audit.md), and [warehouse verification SQL](sql/verification/day05_dimensional_model.sql).

## Power BI

**Executive Overview** brings national arrival trends, year-over-year change, and market mix into one report. Additional pages explore tourism, simulated hotel bookings, and weather and seasonality, with drill-through and supporting views. Open the [Power BI project](dashboards/powerbi/TourismIntelligence-Dashboards.pbip) in Desktop and refresh it from PostgreSQL using the [report setup guide](docs/quickstart.md#open-and-refresh-power-bi).

## Architecture

```mermaid
flowchart LR
    SLTDA["SLTDA monthly PDFs"] --> Tourism["Python PDF extraction and validation"]
    Weather["Open-Meteo archive API"] --> Raw["Raw local files"]
    Tourism --> Validated["Validated tourism CSVs and quality reports"]
    Validated --> Simulator["Seeded booking generator"]
    Simulator --> Raw
    SLTDA --> Raw
    Raw --> Stage["PostgreSQL staging and audit"]
    Validated --> Stage
    Stage --> Silver["dbt Silver views"]
    Silver --> Gold["dbt Gold dimensions, facts and marts"]
    Gold --> BI["Power BI Desktop"]
    Raw --> BronzeLake["SeaweedFS Bronze"]
    Validated --> SilverLake["SeaweedFS Silver"]
    Silver --> SilverLake
    Gold --> GoldLake["SeaweedFS Gold"]
    Airflow["Airflow on Docker Compose"] -.-> Stage
    Airflow -.-> Gold
    Airflow -.-> GoldLake
```

| Technology | Responsibility |
| --- | --- |
| Python 3.12, pdfplumber, pandas | Ingest and validate files, generate reproducible simulation data, and load audited partitions |
| PostgreSQL 17, dbt Core | Persist staging and audit history, build the dimensional warehouse, and run data tests |
| Airflow 3.4, Docker Compose | Run local preflight, replay or refresh, dbt builds, and snapshot publication |
| SeaweedFS, Boto3, PyArrow | Run a local AWS S3-compatible interface and publish verified, Snappy-compressed Parquet snapshots |
| Power BI Desktop, DAX | Model and present warehouse metrics from PostgreSQL |
| GitHub Actions, pytest, Ruff, pip-audit, Gitleaks | Automate tests, quality checks, dependency audits, and secret scanning |

## Data and reliability

- **SLTDA** supplies national monthly arrivals by country of residence with source page lineage. Published subtotals and cumulative figures contain discrepancies, and national arrivals have no destination breakdown. [Tourism audit](docs/tourism_data_quality_audit.md)
- **Open-Meteo** supplies gridded historical weather for five configured destinations. Missing measures stay null. [Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api)
- **Synthetic bookings** are seeded from reviewed arrivals and configurable assumptions. Booking value, realized revenue, and ADR are simulated. [Simulation configuration](config/booking_simulation.json)
- **Warehouse.** Four Silver views feed five conformed dimensions, three facts, and four marts. The facts use market/month, destination/date, and reservation grains. The lake preserves source files in **Bronze**, quality reports and Silver views in **Silver**, and Gold Parquet plus snapshot manifests in **Gold**. [Dimensional model](docs/dimensional_model.md) · [Lake setup](docs/quickstart.md#publish-and-verify-a-snapshot)
- **Incremental loads.** Weather upserts location/date keys. Tourism replaces validated months and bookings replace a validated check-in year. Source fingerprints skip completed inputs on reruns, audit tables record outcomes, and critical tourism issues are quarantined. Airflow gates writes on source preflight, then runs dbt and reconciles the result. The lake publishes its manifest after object verification. [Airflow orchestration](docs/airflow_orchestration.md)

## Testing and security

The recorded dbt build ran **16 models and 92 data tests**. Reported Day 09 coverage comes from separate suites and the combined metric counts both lines and branches. [CI architecture](docs/ci_cd_architecture.md) · [Coverage measurements](docs/local_quality_checks.md#measured-baseline-on-15-december-2026)

| Suite | Tests passed | Line coverage | Combined coverage |
| --- | ---: | ---: | ---: |
| Core | 136 | 81.74% | 78.39% |
| Storage | 53 | 77.98% | 73.66% |

Hosted CI and Extended Integration passed in the Day 09 baseline. The badges show the hosted workflow status for `main`. CI uses read-only workflow permissions, pinned actions, isolated test databases, dependency audits, and secret scanning. Local services bind to loopback and credentials stay in local configuration. [CI controls](docs/ci_cd_architecture.md) · [Dependency security audit](docs/dependency_security_audit.md)

Run the quality checks locally or use the individual suite commands for Airflow, storage, and opt-in integration tests. [Local quality checks](docs/local_quality_checks.md) · [Test suite commands](docs/test_coverage_audit.md#run-each-suite)

## Quick start

```sh
git clone https://github.com/OmashV/sri-lanka-tourism-intelligence-platform.git
cd sri-lanka-tourism-intelligence-platform
```

The [quick start](docs/quickstart.md) covers Python 3.12 setup, PostgreSQL, the official reports and simulation, dbt, Airflow, SeaweedFS, Power BI refresh, and tests. Use the [deterministic CI fixtures](docs/quickstart.md#deterministic-ci-fixtures) to exercise the warehouse without downloading the business inputs.

## Limitations and next steps

The reference build covers 2025 with a 2024 national comparison, five weather locations, and a simulated hotel portfolio. Power BI refresh requires a local warehouse and Desktop, and SeaweedFS runs locally. Future work includes multi-year source handling, broader destination coverage, and deployment validation. See the [project case study](docs/project_case_study.md), [interview preparation](docs/interview_preparation.md), and [v1.0.0 changelog](CHANGELOG.md).
