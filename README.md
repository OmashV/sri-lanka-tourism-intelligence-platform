# sri-lanka-tourism-intelligence-platform

[![CI](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/ci.yml)
[![Extended Integration](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/integration.yml/badge.svg?branch=main&event=workflow_dispatch)](https://github.com/OmashV/sri-lanka-tourism-intelligence-platform/actions/workflows/integration.yml)

A data engineering and business intelligence project for Sri Lanka's tourism
industry. The weather ingestion pipeline uses the
[Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api).

## Weather ingestion

From the project root, install the dependencies and run the extractor with Python 3.12.

```sh
python -m pip install --upgrade -r requirements-bootstrap.txt
python -m pip install -r requirements.txt
python src/ingestion/extract_weather.py --start-date 2025-01-01 --end-date 2025-03-31
```

Dates use `YYYY-MM-DD` and are inclusive. The defaults are `2025-01-01` and
`2025-12-31`. Destinations are read from `config/locations.json`. Each entry
has a unique `name` and numeric `latitude` and `longitude`. Names begin with a
lowercase letter or digit and may contain lowercase letters, digits, underscores,
and hyphens.

Each request fetches one destination and one month's selected dates in the
`Asia/Colombo` time zone. It requests daily maximum and minimum temperatures
and total precipitation. Requests use a 30-second timeout and up to three
retries with exponential backoff for HTTP 429, 500, 502, 503, and 504.

The extractor validates that the response contains exactly one record per
requested day and that the measurement arrays line up with those dates. It
saves the original response body at
`data/raw/weather/location={location}/year={year}/month={month}/weather.json`.
JSON `null` measurements are saved as received and logged with their dates.

Each file is written atomically. A successful rerun replaces the same
destination/month file. A narrower rerun for that month replaces the
previously saved wider range.

The extractor emits JSON log lines to standard error for saved partitions,
missing measurements, and failures. A failed partition leaves any existing
file for that partition in place, and the remaining partitions still run.
The exit code is `0` when every partition succeeds, `1` on configuration or
partition failure, and `2` for invalid CLI arguments.

## Tourism ingestion

Place the original Sri Lanka Tourism Development Authority monthly arrivals reports
under `data/raw/tourism/year=YYYY/month=MM/arrivals.pdf`. Run from the project root
after installing `requirements.txt`.

```powershell
python src/ingestion/extract_tourism.py --year 2025
python src/ingestion/extract_tourism.py --year 2025 --month 05
python src/ingestion/extract_tourism.py --year 2025 --output-dir "data/processed/custom tourism"
```

The default output root is `data/processed/tourism_v2` under the project root.
`--output-dir` sets the root for one invocation. Relative overrides are based on
the current working directory. Downstream Python pipelines can import
`resolve_tourism_output_dir` from `src.ingestion.tourism_paths`. Call it with no
argument for the default, or pass the same override used for ingestion.

The year run processes discovered months in calendar order. It also checks months
with existing published output under the selected root so a removed source is
detected on a rerun. The extractor locates the country-of-residence table by its
section heading and table
headers, verifies the period from the summary and detail tables, and follows the
detail table to the national `TOTAL`. A fast text index selects candidate pages.
`pdfplumber` reads the table geometry, maps physical cells to logical columns, and
uses glyph coordinates when cells span columns or contain fragmented values.

Each validated partition is published under `<output-dir>/year=YYYY/month=MM/`.

| File | Contents |
| --- | --- |
| `country_arrivals.csv` | One country or `Others` bucket per row, with its SLTDA region and applicable subregion, monthly and YTD figures, original label, and one-based PDF page. |
| `monthly_summary.csv` | One national row with the published country-table figures, independent monthly summary figures, and page provenance for both sources. |
| `data_quality_report.json` | Partition status, totals, source pages, check counts by severity, and issues with rule, observed value, expected value, and source location. |

January's `ytd_arrivals`, `previous_year_ytd_arrivals`, and `ytd_change_pct` are
copied from the corresponding monthly fields because January is the first month
of the year. The national summary marks this with `ytd_derived_from_monthly`.
Blank CSV fields represent missing values. Printed zeros remain zero. Subtotals
are used for validation, and SLTDA's classifications and published figures are
preserved. For example, Egypt is under Middle East, and the spelling `Norther
Europe` is normalized to `Northern Europe`.

`PASS` and `WARNING` partitions are published. Warnings record discrepancies
found when comparing printed subtotals, historical and YTD figures, percentages
at their printed precision, and the independently published top-ten market counts. The
national YTD check uses monthly figures from January through the reporting month
in each PDF's summary table, so it also runs when a single month is requested.
An `ERROR` sends the fresh diagnostics and any extracted CSV data to
`<output-dir>/quarantine/year=YYYY/month=MM/`.

The extractor uses a per-partition lock and removes the previous quality report
before reading the source. It stages and verifies all three files, replaces the
two CSVs atomically, then installs `data_quality_report.json` as the completion
marker. A partition is usable only when that marker exists with status `PASS` or
`WARNING`. An interrupted run may leave CSVs in place with no completion marker.
The extractor retries Windows file sharing errors briefly, emits JSON logs on
standard error, and continues through the other months.
Exit codes are `0` when all requested partitions are published, `1` on a missing
or failed partition, and `2` for invalid CLI arguments. The `data/raw/` and
`data/processed/` contents and local `.env` configuration are ignored by Git.

### 2025 tourism data quality

All 12 monthly partitions in `data/processed/tourism_v2` published successfully,
with 1,032 detailed records, zero duplicates, 24 source warnings, and zero critical
errors. National totals reconciled to 2,362,521 arrivals for 2025 and 2,053,465 for
2024. Eight market-level differences between December's published YTD figures and
the sum of monthly detail offset at the national level. Calculate annual, regional,
YoY, and YTD analytics from validated monthly detail.
See the [2025 tourism data quality audit](docs/tourism_data_quality_audit.md) for
the warning details, calculation rules, and Windows output directory workaround.

## Synthetic hotel bookings

From the project root in PowerShell, use the project environment to generate
10,000 synthetic bookings for 2025 with seed 42 and five hotels in each of the
five destinations from `config/locations.json`.

```powershell
.\.venv\Scripts\python.exe .\src\ingestion\generate_bookings.py
.\.venv\Scripts\python.exe .\src\ingestion\generate_bookings.py --year 2025 --records 10000 --seed 42 --tourism-dir .\data\processed\tourism_v2 --output-dir .\data\raw\bookings
```

The generator uses the shared tourism output path, `data/processed/tourism_v2`
by default. All 12 partitions must contain the quality report and both CSVs.
It accepts `PASS` and the reviewed `WARNING` months listed in
[`config/booking_simulation.json`](config/booking_simulation.json) when the
checks report zero critical errors and the monthly counts reconcile. The
default configuration includes all ten reviewed 2025 warning months.

National SLTDA arrivals supply the weights for simulated hotel demand.
The generator divides the requested count among months in proportion to the
sum of each month's country-level `total_arrivals`. It uses largest-remainder
rounding to preserve the exact requested count. Within each month it samples
countries using the same monthly count field. It pools the source `Others`
buckets into `Unspecified` and retains their combined weight.

The simulation configuration defines destination and room type weights, base
room rates, destination price multipliers, rate variation, booking channel
weights, and cancellation and no-show probabilities. Use `--config PATH` to
run with a different assumptions file. Statuses use October 1 of the selected
year by default. Change `reference_month_day` in the configuration or pass
`--reference-date YYYY-MM-DD` for a specific date. A `scheduled` booking has a
booking date after that reference date. `confirmed` bookings are pending,
`checked_in` and `completed` bookings are paid, and `cancelled` and `no_show`
use `not_charged`.

The generator writes `data/raw/bookings/year=YYYY/month=MM/bookings.csv` by
check-in month. `--output-dir` changes the output root. The year-level
`dataset_metadata.json` records the seed, row counts, source paths and
checksums, simulation assumptions, and 25-hotel catalog. Membership in the
catalog is stable even with a small sample. Identical inputs, seed, and pinned
dependencies reproduce the same files. Reruns replace files atomically and
publish the metadata last as the completion marker. Months with zero sampled
bookings contain a header-only CSV.

`total_amount_usd` is the full booking value, including on cancelled bookings.
For simulated realized revenue, sum only rows with `booking_status=completed`
and `payment_status=paid`. The dataset contains synthetic IDs and categorical
payment statuses.

## Day 04 – Local PostgreSQL

The `postgres` Compose service uses PostgreSQL 17 and publishes it at
`127.0.0.1:5434` by default. `DB_PORT` sets the host port for both Compose and
the Python connection helper. PostgreSQL listens on port `5432` inside the
container. The `postgres_data` named volume holds the database files.

From the project root in PowerShell, install the Python dependencies and create
the environment file if needed.

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Add any missing settings from `.env.example` to `.env` and set
`POSTGRES_PASSWORD` to a local password. Use single quotes around values
containing `$` or `#`. Git ignores `.env`. The default database and role are
`tourism_dw` and `tourism_app`. PostgreSQL uses these initialization settings
when it creates the database in an empty volume.

With Docker Desktop running, start the service, wait for the `pg_isready`
health check, and verify the application connection.

```powershell
docker compose up -d --wait postgres
docker compose ps postgres
.\.venv\Scripts\python.exe -m src.database.check_connection
```

The Python check executes `SELECT 1` and returns exit code `1` if it cannot
verify the connection. Application code can use
`src.database.connection.get_engine()` to reuse a SQLAlchemy pool with
connection pre-ping. The helper reads the project-root `.env`. Process
environment variables take precedence. Use `docker compose stop postgres`
to stop the local service while retaining its named volume.

### Initialize and load staging

After the connection check succeeds, apply the versioned migrations and choose
either the full load or an individual dataset. Append `--force` to reload a
snapshot that would otherwise be skipped.

```powershell
.\.venv\Scripts\python.exe -m src.database.init_db
.\.venv\Scripts\python.exe -m src.loading.load_data --dataset all --year 2025

# Individual loads
.\.venv\Scripts\python.exe -m src.loading.load_data --dataset weather --year 2025
.\.venv\Scripts\python.exe -m src.loading.load_data --dataset tourism --year 2025
.\.venv\Scripts\python.exe -m src.loading.load_data --dataset bookings --year 2025
```

`sql/migrations/` creates `staging`, `audit`, `silver`, and `gold`.
`audit.schema_migrations` tracks applied filenames and SHA-256 digests, so
initialization can be rerun. Day 04 loads `staging` and `audit`. The `silver`
and `gold` schemas are reserved for later work.

| Table | Grain and loading strategy |
| --- | --- |
| `staging.weather_daily` | One location and date. Each discovered weather file is validated and upserted with units and source path. A partial month updates its supplied dates. Legitimate missing measurements remain SQL `NULL`. |
| `staging.tourism_arrivals` | One year, month, and source market. The market key hashes normalized SLTDA region, subregion, and country, including the geography of each `Others` row. Published values and PDF page lineage are retained. |
| `staging.tourism_monthly_summary` | One year and month. The loader checks reconciled counts and validation status against the quality report and retains the published monthly and YTD fields. |
| `staging.bookings` | One synthetic booking. The yearly snapshot uses check-in dates to scope replacement and retains source files, exact quoted amounts, and booking and payment statuses. |

Tourism reads all 12 months from the configured `tourism_v2` root and accepts
`PASS` or reviewed `WARNING` partitions with zero critical errors. The reviewed
periods come from `config/booking_simulation.json`. A successful monthly
transaction replaces the detail and summary together and archives the original
quality report. Bookings validate all files declared in `dataset_metadata.json`
before replacing the selected check-in year and archiving that metadata.
Cancelled bookings retain their quoted value. Simulated realized revenue uses
completed, paid bookings.

`audit.pipeline_runs` records the dataset selection, year, status, and counts.
`audit.partition_loads` records successes, skips, and failures with source
fingerprints when available. Tourism fingerprints cover both CSVs and the quality
report. Booking fingerprints cover every declared CSV and the annual metadata.
The loader checks the staged values and the archived JSON document, where
applicable, before skipping an unchanged snapshot. PostgreSQL transaction-level
advisory locks serialize writers for a partition. Successful audit writes commit
with staging, and failures are logged in a separate audit transaction after
rollback. The command continues through independent partitions and exits with
code `1` if any fail. `audit.data_quality_reports` and
`audit.booking_dataset_metadata` preserve the original JSON text by run.

### Verify and shut down

With the default role and database, open a read-only `psql` session to check the
2025 load.

```powershell
docker compose exec -e 'PGOPTIONS=-c default_transaction_read_only=on' postgres psql -X -U tourism_app -d tourism_dw
```

```sql
SELECT count(*) AS weather_rows, count(DISTINCT location_id) AS locations
FROM staging.weather_daily
WHERE weather_date >= DATE '2025-01-01' AND weather_date < DATE '2026-01-01';

SELECT location_id, count(*) AS daily_rows, min(weather_date) AS first_date,
       max(weather_date) AS last_date,
       count(*) FILTER (WHERE temperature_2m_max IS NULL) AS missing_max,
       count(*) FILTER (WHERE temperature_2m_min IS NULL) AS missing_min,
       count(*) FILTER (WHERE precipitation_sum IS NULL) AS missing_precipitation
FROM staging.weather_daily
WHERE weather_date >= DATE '2025-01-01' AND weather_date < DATE '2026-01-01'
GROUP BY location_id ORDER BY location_id;

SELECT count(*) AS market_rows, sum(total_arrivals) AS arrivals_2025,
       sum(previous_year_arrivals) AS arrivals_2024
FROM staging.tourism_arrivals WHERE year = 2025;
SELECT count(*) AS monthly_summaries FROM staging.tourism_monthly_summary WHERE year = 2025;

SELECT count(*) AS staged_booking_rows, count(DISTINCT hotel_id) AS hotels,
       count(*) FILTER (WHERE booking_status <> 'cancelled') AS non_cancelled_bookings
FROM staging.bookings
WHERE check_in_date >= DATE '2025-01-01' AND check_in_date < DATE '2026-01-01';

SELECT count(*) AS completed_paid_bookings,
       coalesce(sum(total_amount_usd), 0) AS simulated_realized_revenue_usd
FROM staging.bookings
WHERE check_in_date >= DATE '2025-01-01' AND check_in_date < DATE '2026-01-01'
  AND booking_status = 'completed' AND payment_status = 'paid';
```

The weather primary key is `(location_id, weather_date)`. The complete 2025
load has 365 daily rows for each of five locations. Bookings use the status
`cancelled` with payment status `not_charged`. The staged row count includes all
statuses so it can reconcile to the source count. The revenue query includes
only completed, paid stays.

### Audit verification

Run these queries in the same read-only `psql` session. The first two show recent
runs and their outcomes. The remaining queries show the last successful
fingerprints, the archived documents, and applied migrations.

```sql
SELECT run_id, dataset_selection, status, started_at, completed_at, row_counts, error_message
FROM audit.pipeline_runs
WHERE reporting_year = 2025 ORDER BY started_at DESC LIMIT 10;

SELECT r.run_id, r.started_at, r.dataset_selection, r.status,
       count(*) FILTER (WHERE p.status = 'SUCCESS') AS loaded,
       count(*) FILTER (WHERE p.status = 'SKIPPED') AS skipped,
       count(*) FILTER (WHERE p.status = 'FAILED') AS failed
FROM audit.pipeline_runs AS r
LEFT JOIN audit.partition_loads AS p USING (run_id)
WHERE r.reporting_year = 2025
GROUP BY r.run_id ORDER BY r.started_at DESC LIMIT 10;

SELECT DISTINCT ON (p.dataset, p.partition_key)
       p.dataset, p.partition_key, p.run_id, p.records_loaded, p.completed_at, p.source_sha256
FROM audit.partition_loads AS p
JOIN audit.pipeline_runs AS r USING (run_id)
WHERE r.reporting_year = 2025 AND p.status = 'SUCCESS'
ORDER BY p.dataset, p.partition_key, p.load_id DESC;

SELECT DISTINCT ON (month) month, validation_status, source_file, source_sha256,
       json_array_length(document->'issues') AS warning_count
FROM audit.data_quality_reports
WHERE year = 2025 ORDER BY month, loaded_at DESC, run_id DESC;

SELECT year, record_count, source_file, source_sha256,
       document->>'seed' AS seed, document->>'is_synthetic' AS is_synthetic
FROM audit.booking_dataset_metadata
WHERE year = 2025 ORDER BY loaded_at DESC, run_id DESC LIMIT 1;

SELECT version, applied_at, source_sha256
FROM audit.schema_migrations ORDER BY version;
```

### Day 04 results

The 2025 load staged 1,825 weather rows, 1,032 tourism detail rows, 12 tourism
summaries, and 10,000 synthetic bookings across 25 hotels. Tourism reconciled to
2,362,521 current-year arrivals and 2,053,465 prior-year arrivals. The audit
recorded 60 weather partitions, 12 tourism partitions, and one booking snapshot.
An unchanged rerun skipped all 73 partitions. A forced reload recorded 73
successes and zero failures.

The 2025 booking rows include 914 cancellations and 9,086 non-cancelled bookings.
The simulated realized revenue query returned USD 10,472,291.47 across 6,243
completed, paid bookings.

The Day 04 automated run reported **129 passed** and **one skipped**. The
follow-up run with the test database guards reported **138 passed** and **one
skipped**. In both runs, the skipped case was the live PostgreSQL integration
test.

Exit `psql` with `\q`, then run `docker compose stop postgres` to stop the service
and retain the volume.

## Day 05 – dbt Core

From the repository root in PowerShell, install dbt in a separate virtual
environment. Use the project's main Python environment for the location export.

```powershell
python -m venv .venv-dbt
.\.venv-dbt\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt
.\.venv-dbt\Scripts\python.exe -m pip install -r requirements-dbt.txt
.\.venv\Scripts\python.exe -m scripts.export_dbt_locations --check
```

If `config/locations.json` changes, regenerate the checked-in location seed
with `.\.venv\Scripts\python.exe -m scripts.export_dbt_locations` and commit
the CSV with the configuration change. The export reuses the weather location
validator. dbt loads the seed into `silver.locations` during `dbt build`.

With PostgreSQL running and the Day 04 staging load complete, set the connection
variables and run the Day 05 build. `dbt/profiles.yml` supplies the four local
defaults shown below and requires `DBT_ENV_SECRET_PASSWORD` from the current
process environment. Enter your local password at the protected prompt.

```powershell
$env:DBT_HOST = '127.0.0.1'
$env:DBT_PORT = '5434'
$env:DBT_USER = 'tourism_app'
$env:DBT_DATABASE = 'tourism_dw'

try {
    $env:DBT_ENV_SECRET_PASSWORD = [PSCredential]::new(
        $env:DBT_USER, (Read-Host 'Local PostgreSQL password' -AsSecureString)
    ).GetNetworkCredential().Password
    .\.venv-dbt\Scripts\dbt.exe debug --project-dir .\dbt --profiles-dir .\dbt --target local
    if ($LASTEXITCODE -ne 0) { throw 'dbt connection verification failed' }

    .\.venv-dbt\Scripts\dbt.exe build --project-dir .\dbt --profiles-dir .\dbt --target local
    if ($LASTEXITCODE -ne 0) { throw 'dbt build or data tests failed' }

    .\.venv-dbt\Scripts\dbt.exe docs generate --project-dir .\dbt --profiles-dir .\dbt --target local
    if ($LASTEXITCODE -ne 0) { throw 'dbt documentation generation failed' }
} finally {
    Remove-Item Env:DBT_ENV_SECRET_PASSWORD -ErrorAction SilentlyContinue
}
```

`dbt debug` verifies the connection. For an offline project check, run `parse`
in place of the three dbt commands above while the profile variables are set.
`dbt build` loads the seed, creates the views and tables, and runs the data
tests. `dbt docs generate` writes the catalog and model lineage to `dbt/target/`.

### Models and metrics

Silver views use the four Day 04 staging tables and link the national monthly
summary to the original tourism quality report in `audit`. Gold tables contain
dimensions, facts, and marts. The `local` target uses `silver` and `gold`.
Additional dev or CI targets should have a distinct base schema per developer
or CI run. A base of `dbt_dev` produces `dbt_dev_silver` and `dbt_dev_gold`.

| Gold layer | Grain and use |
| --- | --- |
| Dimensions | One row per date, configured destination, normalized country, SLTDA market, or synthetic hotel. |
| Weather fact | One observation per destination and date. |
| Tourism fact | One SLTDA market per reporting month, using the first date of that month. Geographic `Others` retain their own market keys and share the `Unspecified` country member. |
| Booking fact | One reservation, with separate booking, check-in, and check-out date keys. |
| Tourism marts | One national row per month and one row per reporting year and country member. |
| Booking and weather marts | Separate tables at month and destination grain. |

- **Tourism.** YoY and YTD use validated monthly detail counts. YTD requires coverage from January through the reporting month. Published percentages and cumulative values remain available for comparison. SLTDA arrivals are national and supply no destination allocation.
- **Bookings.** Realized revenue counts completed, paid reservations. ADR divides this revenue by completed room nights. All metrics for a reservation go to its check-in month, including stays crossing month boundaries. The results describe synthetic bookings only. National arrivals were simulation inputs, and the models contain no per-night allocation or occupancy measure.
- **Weather.** Monthly averages and totals use valid daily measurements. Each measure has a separate count, and an all-missing measure stays null.

### Verify the 2025 build

The dbt tests cover keys, fact grains, relationships, unit handling, source
reconciliation, missing data, and booking and revenue rules. Published tourism
rate and YTD discrepancies remain visible for review. After building `local`,
pipe [the read-only verification SQL](sql/verification/day05_dimensional_model.sql)
to the Compose container from the repository root.

```powershell
Get-Content -Raw .\sql\verification\day05_dimensional_model.sql |
    docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U tourism_app -d tourism_dw
```

The queries compare the 2025 source and Gold results and list the 24 reviewed
warnings and eight year-end market YTD discrepancies. The 2025 references
belong to that load. See the [dimensional model](docs/dimensional_model.md) for
keys and lineage and the [tourism audit](docs/tourism_data_quality_audit.md) for
the source limitations and supporting evidence.

## Day 06 – Local Airflow

Day 06 adds Airflow 3.4.0 with Python 3.12 and `LocalExecutor` to the existing
Compose project. It uses a separate PostgreSQL service and volume for Airflow
metadata. The API server, scheduler, and DAG processor start after metadata
migration. The scheduler and its task processes reach the warehouse at
`postgres:5432` over the Compose network. The Windows connection still uses
the warehouse host port `5434` by default.

### Build, initialize, and start

From the repository root in normal Windows PowerShell with Docker Desktop
running, keep the existing warehouse `.env` and use the same Compose project
name as Day 04. If you previously specified a name with `-p`, add that same
option to `$airflowCompose` below. The repository uses modern Docker Compose v2.

```powershell
.\airflow\scripts\Set-AirflowEnvironment.ps1
$airflowCompose = @('--env-file', '.env', '-f', 'compose.yaml', '-f', 'compose.airflow.yaml')

docker compose @airflowCompose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Airflow Compose validation failed' }

docker compose @airflowCompose build airflow-init
if ($LASTEXITCODE -ne 0) { throw 'Airflow image build failed' }

docker compose @airflowCompose up -d --no-build --wait airflow-api-server airflow-scheduler airflow-dag-processor
if ($LASTEXITCODE -ne 0) { throw 'Airflow did not become healthy' }

docker compose @airflowCompose ps -a postgres airflow-metadata airflow-init airflow-api-server airflow-scheduler airflow-dag-processor
```

The `up` command starts `airflow-metadata` and runs `airflow-init` before the
Airflow services come up. The initializer migrates the Airflow database and
creates or updates the three-slot `tourism_warehouse` task pool.
`airflow-init` should exit with code `0`. The other Airflow services
should show `healthy`. The command leaves the warehouse service out of the
startup dependency graph. To run just the metadata initialization again, use
`docker compose @airflowCompose run --rm airflow-init`.

The PowerShell helper uses Windows DPAPI to store the Airflow metadata
password, JWT signing secret, API secret, and Fernet key in the ignored
`.airflow-local/secrets.json` file. Keep that file with the metadata volume and
rerun the helper from the same Windows account in each PowerShell session that
uses this Compose overlay. The helper loads these secrets into the current
process environment. If PowerShell restricts script files, open the helper,
review its contents, and paste the block into the interactive PowerShell
prompt from the repository root. Then continue with `$airflowCompose` above.
Compose supplies warehouse credentials to the scheduler from the existing
`.env`. Use `config --quiet` to validate without printing the expanded
configuration.

The image builds separate pipeline, dbt and storage virtual environments under
`/opt/tourism/venvs`. The scheduler mounts `data/raw` and
`data/processed/tourism_v2` read-only. Airflow logs and dbt artifacts have named
volumes, and `/tmp` is writable inside the container. Rebuild the image after
changing the baked-in DAGs, project code, or dependencies.

### Sign in and run the smoke test

Airflow uses SimpleAuthManager for local development. Open the UI and sign in
as `admin`. [Local Airflow UI](http://127.0.0.1:8082)

Retrieve the generated password in a private PowerShell window when you need
it. The initializer saves it in a restricted file on the Airflow auth volume.
This command prints the password to your local terminal.

```powershell
$airflowLogin = docker compose @airflowCompose exec -T airflow-api-server cat /opt/airflow/auth/private/passwords.json | ConvertFrom-Json
$airflowLogin.admin
Remove-Variable airflowLogin
```

In the UI, unpause `tourism_infrastructure_smoke`, trigger it manually, and
check that `verify_task_execution` succeeds. Its task log should contain
`Tourism Airflow smoke test succeeded.` The DAG exercises parsing, scheduling,
task execution, and logging and has no schedule.

### Demonstrate retries and recovery

`tourism_failure_demo` is a manual DAG with two log-only tasks. It uses only
Airflow's own run state and task logs. To load the new DAG into the existing
Airflow stack, rerun the image build and Airflow startup commands above.

1. In the Airflow UI, open `tourism_failure_demo`, unpause it, and choose **Trigger**.
   Leave `should_fail` off. In **Grid**, both tasks should show `success`.
2. Trigger a new run with `should_fail` on. Watch `demonstrate_failure` go to
   `up_for_retry`. Airflow retries it once after a 15-second delay. Open its
   **Logs** to see the intentional error in both attempts, even if the retry
   state has already passed.
3. After the second attempt, `demonstrate_failure` should show `failed` and
   `confirm_success` should show `upstream_failed`. The dependent task never ran.
4. Trigger a fresh run with `should_fail` off. Both tasks should succeed again.
   The failed run stays in the grid so you can compare the outcomes.

### Replay or refresh the warehouse snapshot

After rebuilding the Airflow image and confirming the warehouse is running,
unpause `tourism_snapshot_pipeline` in the UI and trigger it manually. The
defaults are reporting year `2025`, `mode=replay`, and `force=false`. All three input checks
must pass before the loaders can write. A successful load of all three datasets
allows dbt to build and test its models, then a read-only check reconciles
the selected year.

Choose `mode=refresh` to fetch weather from Open-Meteo and rebuild tourism and
synthetic booking snapshots in a per-run Docker volume directory. Supply all
12 official SLTDA PDFs in `data/raw/tourism/year=YYYY/month=MM/arrivals.pdf`
before triggering. The project stages those files locally and fails if any are
missing. The Windows dataset mounts remain read-only in both modes.
See the [Airflow orchestration guide](docs/airflow_orchestration.md) for the
task graph, CLI triggering, isolated tests and recovery.

### Check connections and stop Airflow

```powershell
Invoke-RestMethod http://127.0.0.1:8082/api/v2/monitor/health | ConvertTo-Json -Depth 4
docker compose @airflowCompose exec -T airflow-scheduler /opt/tourism/venvs/pipeline/bin/python -m src.database.check_connection
docker compose @airflowCompose exec -T airflow-scheduler /opt/tourism/venvs/dbt/bin/dbt debug --project-dir /opt/tourism/dbt --profiles-dir /opt/tourism/dbt --target local
```

Both connection checks target the existing warehouse and leave its staged and
Gold data intact. The Python check runs `SELECT 1` and `dbt debug` verifies the
configured adapter connection. Check the status fields in the Airflow health
response for metadata, scheduler, and DAG processor health.

Stop only the Airflow services and keep all named volumes.

```powershell
docker compose @airflowCompose stop airflow-scheduler airflow-dag-processor airflow-api-server airflow-init airflow-metadata
Remove-Item Env:AIRFLOW_METADATA_PASSWORD, Env:AIRFLOW_LOCAL_JWT_SECRET, Env:AIRFLOW_LOCAL_API_SECRET, Env:AIRFLOW_LOCAL_FERNET_KEY -ErrorAction SilentlyContinue
```

## Day 08 – Local S3 object storage

SeaweedFS 4.54 runs `weed mini` in the `seaweedfs` service. The image is pinned
to its Docker Hub manifest digest. Only the S3 port is published, at
`http://127.0.0.1:8333`. Containers in the same Compose project use
`http://seaweedfs:8333`. Data stays in the `seaweedfs_data` named volume at
`/data`. The service uses generated local credentials, and the explicit S3
identity file keeps authentication enabled even if credentials are missing.
The health check expects an unsigned bucket-list request to return HTTP 403.
[SeaweedFS 4.54 release](https://github.com/seaweedfs/seaweedfs/releases/tag/4.54)

### Configure and start from PowerShell

Run from the repository root with the existing PostgreSQL `.env` in place.
Use Python 3.12 for `.venv-storage` to keep Botocore's `python-dateutil` 2.x
requirement separate from the existing pipeline's 4.x pin. Boto3 and Botocore
are pinned to 1.44.23, and PyArrow is pinned to 26.0.1.

```powershell
python -m venv .venv-storage
.\.venv-storage\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt
.\.venv-storage\Scripts\python.exe -m pip install -r requirements-storage.txt
.\storage\scripts\Set-StorageEnvironment.ps1
```

If Windows disallows running `.ps1` files, display the helper with
`Get-Content -Raw .\storage\scripts\Set-StorageEnvironment.ps1`, review its
contents, and paste the script text into PowerShell from the repository root.

Use the same Compose project name as the warehouse and Airflow. If those were
started with `-p`, include that same option in `$storageCompose`.

```powershell
$storageCompose = @('--env-file', '.env', '--env-file', '.env.storage', '-f', 'compose.yaml', '-f', 'compose.storage.yaml')
docker compose @storageCompose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Storage Compose validation failed' }
docker compose @storageCompose up -d --wait --wait-timeout 120 seaweedfs
if ($LASTEXITCODE -ne 0) { throw 'SeaweedFS did not become healthy' }
docker compose @storageCompose ps seaweedfs
```

On first run, the helper generates and stores local-only keys in `.env.storage`.
Later runs reuse those keys. The file holds plaintext development credentials
and is excluded from Git and Docker build contexts. The helper loads only Day 08
settings into the current PowerShell process. Compose forwards only the two
local keys under the `AWS_*` names SeaweedFS expects inside its container. Use
`config --quiet` because expanded Compose configuration includes the keys.

### Create buckets and verify authenticated access

```powershell
.\.venv-storage\Scripts\python.exe -m src.storage.init_buckets
if ($LASTEXITCODE -ne 0) { throw 'Local bucket initialization failed' }
.\.venv-storage\Scripts\python.exe -m src.storage.check_connection
if ($LASTEXITCODE -ne 0) { throw 'Local storage smoke test failed' }

# Offline unit tests with fixture credentials and stubbed S3 calls.
.\.venv-storage\Scripts\python.exe -m pip install pytest==9.2.0
.\.venv-storage\Scripts\python.exe -m pytest storage/tests -q

# Stop storage while retaining its objects and the named volume.
docker compose @storageCompose stop seaweedfs
```

Initialization is repeatable and creates `tourism-bronze`, `tourism-silver`
and `tourism-gold` only when missing. The smoke test checks a signed bucket
list and conditionally uploads one unique object under `_smoke-tests/day08/`
in the bronze bucket. It compares the downloaded SHA-256 and cleans up using
the upload's ETag and version ID when present. If the upload is rejected or
its outcome is ambiguous, the check leaves the key alone.

Python process settings override `.env.storage`. Local mode requires an
explicit approved HTTP endpoint on port 8333 and uses path-style addressing.
A same-network container can use `S3_ENDPOINT_URL=http://seaweedfs:8333` with
the local keys supplied to that container. The Airflow deployment still uses
its existing dependencies and configuration.

The reusable client also supports future AWS use through an explicit
`S3_BACKEND=aws` process setting. In that mode, unset `S3_ENDPOINT_URL`. The
client ignores `.env.storage`, resolves AWS endpoints over HTTPS, and uses the
standard AWS credential provider chain. Both Day 08 commands require local mode.

### Publish and verify the data lake

Run from the repository root after starting PostgreSQL and SeaweedFS and
creating the three buckets. Install the publication dependencies into
`.venv-storage` using `requirements-storage.txt` above. The commands use the
warehouse connection settings from `.env` and local S3 settings from
`.env.storage`.

```powershell
.\.venv-storage\Scripts\python.exe -m src.storage.publish_snapshot --year 2025 --dry-run
.\.venv-storage\Scripts\python.exe -m src.storage.publish_snapshot --year 2025
.\.venv-storage\Scripts\python.exe -m src.storage.verify_snapshot --year 2025
```

Dry-run validates the configured source partitions, checks their fingerprints
against the last successful warehouse loads and checks temporary Parquet
exports. It opens a read-only PostgreSQL transaction and makes no S3 requests.
If the local files differ from the loaded inputs or the warehouse checks fail,
publication stops. Load the intended source snapshot and rebuild dbt models
through the existing warehouse workflow before retrying.

- **Bronze** preserves the original SLTDA PDFs, Open-Meteo JSON, synthetic
  booking CSVs and booking metadata. **Silver** preserves the validated
  tourism CSVs and original quality reports, including approved warnings, and
  adds four dbt view exports. The publisher reads only configured source
  partitions.
- **Gold** publishes five full dimensions and seven reporting-year fact and
  mart tables. Bookings use check-in year. Each tabular export is one
  Snappy-compressed Parquet file per reporting year or full dimension, ordered
  by its key or grain. PostgreSQL numeric values remain exact decimals.
  JSON and UUID fields in Parquet are stored as text.
- Each successful publication writes one small JSON manifest under
  `snapshots/year=YYYY/` in the gold bucket. It lists the exact content-addressed
  keys, SHA-256 hashes, sizes, row counts, schemas and lineage. A manifest
  becomes visible only after every object has been downloaded and verified.
  Use the listed keys to read a snapshot. The shared object prefixes also
  hold files from previous or incomplete publications.
- Verification defaults to the latest committed manifest for the year. To
  verify an earlier one, pass `--snapshot-id` with the identifier from its
  manifest filename. Verification checks the downloaded bytes and reconciles
  the Parquet figures against the current read-only warehouse. A past snapshot
  can still be retrieved if its figures differ from the current warehouse.
  The frozen 2025 reconciliation applies only to 2025.

### Publish through Airflow

From the repository root in PowerShell, load both local configurations and
use the same Compose project name as the existing warehouse. Build the shared
Airflow image through `airflow-init` once.

```powershell
.\airflow\scripts\Set-AirflowEnvironment.ps1
.\storage\scripts\Set-StorageEnvironment.ps1
$lakeCompose = @('--env-file', '.env', '--env-file', '.env.storage', '-f', 'compose.yaml', '-f', 'compose.airflow.yaml', '-f', 'compose.storage.yaml', '-f', 'compose.storage-airflow.yaml')

docker compose @lakeCompose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Lake Airflow Compose validation failed' }
docker compose @lakeCompose build airflow-init
if ($LASTEXITCODE -ne 0) { throw 'Airflow image build failed' }
docker compose @lakeCompose up -d --wait postgres seaweedfs
if ($LASTEXITCODE -ne 0) { throw 'Warehouse or SeaweedFS did not become healthy' }
.\.venv-storage\Scripts\python.exe -m src.storage.init_buckets
if ($LASTEXITCODE -ne 0) { throw 'Local bucket initialization failed' }
docker compose @lakeCompose up -d --no-build --wait airflow-api-server airflow-scheduler airflow-dag-processor
if ($LASTEXITCODE -ne 0) { throw 'Airflow did not become healthy' }
```

Unpause `tourism_data_lake_pipeline` in the Airflow UI and choose **Trigger**.
The reporting year defaults to `2025`. The DAG runs on demand and allows one
active run. Follow the `publish_manifest` log for the final snapshot key.
The scheduler reads the local credentials through a Compose secret and uses
`http://seaweedfs:8333`. The Day 06 Compose stack can still run independently.
See the [lake orchestration guide](docs/airflow_orchestration.md#day-08-data-lake-orchestration)
for retry behavior, consistency guarantees and optional triggering after a
warehouse replay.

## Tests

```sh
python -m pytest -q -ra
```

The default run uses `requirements.txt` and includes the Day 06 source and
warehouse preflight tests. Its weather, tourism, booking and loader tests use
temporary fixtures or mocked services. The [test audit](docs/test_coverage_audit.md)
lists the exact commands for the separate Airflow SDK, storage, and opt-in
integration suites.

The [Day 09 local quality guide](docs/local_quality_checks.md) covers Ruff,
coverage reports and separate dependency audits for the installed environments.
The [CI architecture](docs/ci_cd_architecture.md) covers the `CI Gate`, the manual
`Integration Gate` and commands for reproducing both workflows locally. The manual
workflow builds the Airflow image once, checks its DAGs and installed dependencies,
and publishes a synthetic PostgreSQL/dbt snapshot to disposable SeaweedFS.
The [Power BI packaging notes](docs/ci_cd_architecture.md#power-bi-packaging)
explain what a fresh checkout contains.

### Run the optional PostgreSQL integration test

The test requires one environment variable, `TOURISM_TEST_DATABASE_URL`. Its
value must be a `postgresql+psycopg` URL for `tourism_dw_test` using the
`tourism_dw_test_runner` login. It skips when the variable is unset. Before each
database checkout, the test verifies the connected database, login, and active
role. It requires the restricted login to own the test database.

From the project root in PowerShell, run these one-time setup commands against
the `postgres` maintenance database. Choose a separate test password when
`psql` prompts for it.

```powershell
docker compose exec postgres psql -X -U tourism_app -d postgres -v ON_ERROR_STOP=1 -c 'CREATE ROLE tourism_dw_test_runner LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;'
docker compose exec postgres psql -X -U tourism_app -d postgres -v ON_ERROR_STOP=1 -c '\password tourism_dw_test_runner'
docker compose exec postgres psql -X -U tourism_app -d postgres -v ON_ERROR_STOP=1 -c 'CREATE DATABASE tourism_dw_test OWNER tourism_dw_test_runner;'
```

Run the test with the test password. The URL uses the default host port `5434`.
If you configured a different host port, use it in the URL.

```powershell
$testCredential = [PSCredential]::new('tourism_dw_test_runner', (Read-Host 'Test role password' -AsSecureString))
$encodedTestPassword = [Uri]::EscapeDataString($testCredential.GetNetworkCredential().Password)
$env:TOURISM_TEST_DATABASE_URL = "postgresql+psycopg://tourism_dw_test_runner:${encodedTestPassword}@127.0.0.1:5434/tourism_dw_test"
try {
    .\.venv\Scripts\python.exe -m pytest tests/ -ra -m postgres_integration
} finally {
    Remove-Item Env:TOURISM_TEST_DATABASE_URL
    Remove-Variable testCredential, encodedTestPassword
}
```
