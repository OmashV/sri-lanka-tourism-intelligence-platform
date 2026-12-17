# Interview preparation

### How did you decide the grain of each fact?

Tourism is one SLTDA market per reporting month, weather is one configured destination per day, and bookings are one reservation. Date keys can support filters across subject areas at an appropriate reporting grain. A geographic `Others` row keeps its market key while mapping to the shared `Unspecified` country member. [Dimensional model](dimensional_model.md)

### How did you validate the PDF extraction?

The parser identifies candidate pages, reconstructs table cells, retains the source page, and compares monthly detail with national totals from the detail and summary tables. Critical issues quarantine a partition. Reviewed warnings preserve source discrepancies for analysis, and the completion report tells consumers whether the partition is valid. [Tourism quality audit](tourism_data_quality_audit.md)

### Why derive year-over-year and year-to-date figures?

Monthly detail reconciles to the national counts. The build calculates comparative metrics from validated monthly figures and requires contiguous coverage for year-to-date totals. Eight December market-level YTD differences cancel out nationally, so the published values remain visible for comparison. [Tourism quality audit](tourism_data_quality_audit.md)

### What makes a warehouse reload safe?

Weather upserts by location and date. The tourism loader replaces a month's detail and summary in one transaction. The bookings loader validates the year's declared files and replaces the check-in year atomically. Source fingerprints and audit records let reruns skip inputs already loaded successfully. [Loader entry point](../src/loading/load_data.py) · [Airflow orchestration](airflow_orchestration.md)

### What does simulated realized revenue include?

It sums the booking value of reservations with completed status and paid payment status. ADR divides this simulated revenue by completed room nights. Each reservation is attributed to its check-in month, which simplifies reporting and limits per-night analyses. [Dimensional model](dimensional_model.md)

### Why use a manifest for the lake?

The manifest identifies a consistent set of content-addressed objects with hashes, sizes, row counts, schemas, and lineage. It is published after object verification so consumers can read a committed snapshot using the manifest's exact keys. The same source and output bytes can reuse the existing objects. [Snapshot publication](quickstart.md#publish-and-verify-a-snapshot)

### What does Airflow orchestrate?

Replay uses prepared local inputs. Refresh stages official PDF copies, fetches weather, and generates bookings in a run-scoped directory. Preflight checks precede writes, then loaders and dbt build the warehouse and a read-only check reconciles the result. A separate on-demand DAG publishes the lake snapshot. [DAGs and retries](airflow_orchestration.md)

### How do the fixtures relate to the business build?

The CI fixtures use deterministic 2096 inputs, disposable PostgreSQL, and local SeaweedFS where required. They run the project migrations, models, data tests, and reconciliation without relying on the 2025 PDFs or warehouse. The original-report suite checks source layouts and known discrepancies separately. [CI architecture](ci_cd_architecture.md) · [Test suite commands](test_coverage_audit.md#run-each-suite)

### What do the coverage numbers measure?

The core suite reported 81.74% line coverage and 78.39% combined line and branch coverage. Storage reported 77.98% and 73.66%, respectively. The suites have different source scopes, so they provide separate measures rather than a repository-wide aggregate. [Coverage baseline](local_quality_checks.md#measured-baseline-on-15-december-2026)

### How would you extend the platform?

I would prioritize multi-year PDF layout tests and provenance for upstream revisions. A hosted deployment would first validate credentials, object permissions, concurrency, monitoring, infrastructure recovery, and Power BI refresh. The portfolio demonstrates the S3 interface against a local SeaweedFS service. [Case study](project_case_study.md#scope-and-future-work)
