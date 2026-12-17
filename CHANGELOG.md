# Changelog

## v1.0.0 (release candidate)

- Added validated SLTDA PDF and Open-Meteo weather ingestion, plus a reproducible 2025 synthetic booking generator.
- Added PostgreSQL migrations and audited, fingerprint-based staging loads. dbt builds 16 models and exercises 92 data quality checks.
- Added Airflow replay and refresh DAGs, warehouse reconciliation, and local lake publication.
- Added authenticated local SeaweedFS buckets and Bronze, Silver, and Gold snapshots with Parquet exports and a verified manifest.
- Prepared the Power BI report and semantic model for distribution as an editable Desktop project.
- Added CI and Extended Integration workflows with isolated PostgreSQL and SeaweedFS fixtures, automated testing, static checks, and security scans.
- Documented the workstation setup, the business and CI inputs, source attribution, and the engineering case study. [Quick start](docs/quickstart.md) · [Case study](docs/project_case_study.md)
