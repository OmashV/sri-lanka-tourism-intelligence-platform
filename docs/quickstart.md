# Quick start

Use the business-data setup to reproduce the 2025 warehouse and refresh Power BI. The [deterministic CI fixtures](#deterministic-ci-fixtures) exercise the engineering workflow in disposable infrastructure.

## Clone and set up Python

The full workstation walkthrough uses Windows PowerShell, Python 3.12, Docker Desktop with Compose v2, and Power BI Desktop. Run the commands from the repository root in the same session. Linux commands for CI and quality checks appear in the [CI guide](ci_cd_architecture.md#reproduce-locally) and [local quality guide](local_quality_checks.md#linux-setup-and-execution).

~~~powershell
git clone https://github.com/OmashV/sri-lanka-tourism-intelligence-platform.git
Set-Location sri-lanka-tourism-intelligence-platform
py -3.12 -m venv .venv
py -3.12 -m venv .venv-dbt
py -3.12 -m venv .venv-storage
py -3.12 -m venv .venv-quality

$corePython = '.\.venv\Scripts\python.exe'
$dbtPython = '.\.venv-dbt\Scripts\python.exe'
$storagePython = '.\.venv-storage\Scripts\python.exe'
$qualityPython = '.\.venv-quality\Scripts\python.exe'

foreach ($venvPython in @($corePython, $dbtPython, $storagePython, $qualityPython)) {
    & $venvPython -m pip install --upgrade -r requirements-bootstrap.txt
    if ($LASTEXITCODE -ne 0) { throw "Bootstrap failed for $venvPython" }
}
& $corePython -m pip install -r requirements.txt -c requirements-dev.txt pytest-cov
& $dbtPython -m pip install -r requirements-dbt.txt dbt-core==1.11.17
& $storagePython -m pip install -r requirements-storage.txt -c requirements-dev.txt pytest pytest-cov
& $qualityPython -m pip install -r requirements-dev.txt
~~~

Storage uses a separate venv because Botocore and the core pipeline require different versions of `python-dateutil`.

## Start PostgreSQL and apply migrations

~~~powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
notepad .env
~~~

Set `POSTGRES_PASSWORD` to a strong local password in the editor and save the file. The example sets the database to `tourism_dw`, user to `tourism_app`, and host address to `127.0.0.1:5434`, which match the report's local database setup. Use single quotes around values containing dollar signs or hash characters. PostgreSQL reads the initialization password when it creates a volume. Use the existing login for an initialized stack.

~~~powershell
docker compose up -d --wait postgres
docker compose ps postgres
& $corePython -m src.database.check_connection
& $corePython -m src.database.init_db
~~~

The migration runner checks applied migration digests. Stop PostgreSQL and retain its data with `docker compose stop postgres`.

## Obtain and load the 2025 business snapshot

1. Download the **12 monthly** January–December 2025 reports from the official SLTDA page. Save each as `data/raw/tourism/year=2025/month=MM/arrivals.pdf`, replacing `MM` with a zero-padded month. Keep the publisher's reports in local storage. These reports contain the 2024 comparison figures. [SLTDA monthly arrivals](https://www.sltda.gov.lk/en/monthly-tourist-arrivals-reports-2025)
2. Fetch Open-Meteo daily maximum and minimum temperature and precipitation for five configured destinations. The extractor saves the gridded historical API responses by location and month. Open-Meteo's free API terms cover non-commercial use. Attribute Open-Meteo under CC BY 4.0 when sharing derived outputs and identify transformations. Review the provider's access terms for commercial use. [Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) · [Open-Meteo terms](https://open-meteo.com/en/terms)
3. Run the extraction, simulation, and loader in order. Resolve errors before continuing.

~~~powershell
& $corePython -m src.ingestion.extract_weather --start-date 2025-01-01 --end-date 2025-12-31
& $corePython -m src.ingestion.extract_tourism --year 2025
& $corePython -m src.ingestion.generate_bookings --year 2025 --records 10000 --seed 42
& $corePython -m src.loading.load_data --dataset all --year 2025
~~~

Weather and bookings go to `data/raw/`. Tourism writes two CSVs and a completion report per month under `data/processed/tourism_v2/`. The loader accepts `PASS` and reviewed `WARNING` partitions with zero critical errors. Review the diagnostics for a quarantined month. Use full-month weather date ranges on reruns because a narrower request replaces the saved response for that month. Use `--dataset weather`, `--dataset tourism` or `--dataset bookings` for individual loads. `--force` bypasses the fingerprint skip for an intentional reload. [Tourism data quality audit](tourism_data_quality_audit.md) · [Booking simulation assumptions](../config/booking_simulation.json)

## Build and validate dbt

Use the defaults below or set the four connection variables to match your `.env`. Enter the warehouse password when prompted.

~~~powershell
& $corePython -m scripts.export_dbt_locations --check
$dbtCommand = '.\.venv-dbt\Scripts\dbt.exe'
$dbtOptions = @('--project-dir', 'dbt', '--profiles-dir', 'dbt', '--target', 'local')
$env:DBT_HOST = '127.0.0.1'
$env:DBT_PORT = '5434'
$env:DBT_USER = 'tourism_app'
$env:DBT_DATABASE = 'tourism_dw'

try {
    $env:DBT_ENV_SECRET_PASSWORD = [PSCredential]::new(
        $env:DBT_USER, (Read-Host 'Local PostgreSQL password' -AsSecureString)
    ).GetNetworkCredential().Password
    & $dbtCommand debug @dbtOptions
    if ($LASTEXITCODE -ne 0) { throw 'dbt connection verification failed' }
    & $dbtCommand build @dbtOptions
    if ($LASTEXITCODE -ne 0) { throw 'dbt build or data tests failed' }
    & $dbtCommand docs generate @dbtOptions
    if ($LASTEXITCODE -ne 0) { throw 'dbt documentation generation failed' }
} finally {
    Remove-Item Env:DBT_ENV_SECRET_PASSWORD -ErrorAction SilentlyContinue
}

Get-Content -Raw sql/verification/day05_dimensional_model.sql |
    docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U tourism_app -d tourism_dw
~~~

`dbt build` loads the checked-in location seed. If you change the location configuration, regenerate the seed with `& $corePython -m scripts.export_dbt_locations`. The read-only verification SQL compares the build against the expected 2025 counts. [Dimensional model](dimensional_model.md) · [2025 verification SQL](../sql/verification/day05_dimensional_model.sql)

## Start Airflow

The scheduler requires the `data/raw` and `data/processed/tourism_v2` folders prepared above and mounts them read-only. The helper generates separate Airflow secrets, stores them using Windows DPAPI, and loads them into the current PowerShell process. Reuse the same Compose project name for every overlay. Build the shared image on the first run or after changes to its contents.

~~~powershell
.\airflow\scripts\Set-AirflowEnvironment.ps1
$airflowCompose = @('--env-file', '.env', '-f', 'compose.yaml', '-f', 'compose.airflow.yaml')
docker compose @airflowCompose config --quiet
docker compose @airflowCompose build airflow-init
docker compose @airflowCompose up -d --no-build --wait airflow-api-server airflow-scheduler airflow-dag-processor
docker compose @airflowCompose ps -a
~~~

Open the local Airflow UI and sign in as `admin`. Retrieve the generated password in a private local terminal.

~~~powershell
$tourismAirflowLogin = docker compose @airflowCompose exec -T airflow-api-server cat /opt/airflow/auth/private/passwords.json | ConvertFrom-Json
$tourismAirflowLogin.admin
Remove-Variable tourismAirflowLogin
~~~

Unpause and trigger `tourism_infrastructure_smoke` to verify task execution. Trigger `tourism_snapshot_pipeline` to replay the 2025 files. The `refresh` mode uses the mounted SLTDA reports, fetches weather, and rebuilds the inputs in a run-scoped volume. [Airflow UI](http://127.0.0.1:8082) · [DAG parameters, retries and recovery](airflow_orchestration.md)

## Configure SeaweedFS

The helper generates local credentials in `.env.storage` on first use and reuses them on subsequent runs. The S3 listener is `127.0.0.1:8333`. If PowerShell restricts running either environment helper, review its contents and run them in the current session.

~~~powershell
.\storage\scripts\Set-StorageEnvironment.ps1
$storageCompose = @('--env-file', '.env', '--env-file', '.env.storage', '-f', 'compose.yaml', '-f', 'compose.storage.yaml')
docker compose @storageCompose config --quiet
docker compose @storageCompose up -d --wait --wait-timeout 120 seaweedfs
& $storagePython -m src.storage.init_buckets
& $storagePython -m src.storage.check_connection
~~~

The authenticated smoke check writes and cleans up a unique temporary object. Keep `S3_BACKEND=local` for this setup. Use `config --quiet` because expanded Compose configuration prints resolved secrets. Stop storage and retain its objects with `docker compose @storageCompose stop seaweedfs`.

## Publish and verify a snapshot

Use the warehouse and sources from the same successful load. Dry-run checks source fingerprints and Parquet exports using a read-only warehouse transaction and skips S3. Publication writes to the configured local buckets. Verification downloads the manifest objects, checks hashes and Parquet metadata, and reconciles results against the current warehouse.

~~~powershell
& $storagePython -m src.storage.publish_snapshot --year 2025 --dry-run
& $storagePython -m src.storage.publish_snapshot --year 2025
& $storagePython -m src.storage.verify_snapshot --year 2025
~~~

Save the snapshot ID from the publication output. Add `--snapshot-id <id>` to verify a specific committed manifest. Consumers use the object keys from the Gold manifest under `snapshots/year=2025/`. Bronze includes the original PDFs. Keep that bucket in your private development store.

### Publish through Airflow

After building the Airflow image and initializing the buckets, apply the storage overlay to the same Compose project. The scheduler reads credentials via a Compose secret and uses `http://seaweedfs:8333`.

~~~powershell
$lakeCompose = @('--env-file', '.env', '--env-file', '.env.storage', '-f', 'compose.yaml', '-f', 'compose.airflow.yaml', '-f', 'compose.storage.yaml', '-f', 'compose.storage-airflow.yaml')
docker compose @lakeCompose config --quiet
docker compose @lakeCompose up -d --wait postgres seaweedfs
docker compose @lakeCompose up -d --no-build --wait airflow-api-server airflow-scheduler airflow-dag-processor
~~~

Unpause and trigger `tourism_data_lake_pipeline` in the UI. Check `publish_manifest` for the committed snapshot key. [Lake orchestration](airflow_orchestration.md#day-08-data-lake-orchestration)

## Open and refresh Power BI

1. Open [TourismIntelligence-Dashboards.pbip](../dashboards/powerbi/TourismIntelligence-Dashboards.pbip) in Power BI Desktop for Windows. Enable Power BI project support under **Options > Preview features** if your Desktop version requires it.
2. Select **Home > Refresh**, and enter the local PostgreSQL credentials when prompted for `127.0.0.1:5434` and database `tourism_dw`. If you changed the host, port, or database, update each PostgreSQL source in Power Query before refreshing.
3. Verify **Executive Overview** against the 2025 totals and inspect the report pages. Desktop keeps local settings and the data cache in ignored `.pbi` directories.

Power BI imports from the warehouse Gold tables. [Microsoft's PBIP documentation](https://learn.microsoft.com/en-us/power-bi/developer/projects/projects-overview)

## Run automated tests

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\ci\Run-QualityChecks.ps1 --offline
& $qualityPython scripts/ci/validate_config.py compose
& $qualityPython scripts/ci/validate_config.py powerbi
~~~

The offline runner checks Ruff lint and formatting, then runs the core and storage coverage suites. The default runner also audits installed dependencies. Power BI validation uses Git's file list. To run the original-report cases after downloading all 12 PDFs:

~~~powershell
$env:TOURISM_TEST_PDF_ROOT = (Resolve-Path data/raw/tourism).Path
try {
    & $corePython -m pytest tests -ra -m pdf_integration
} finally {
    Remove-Item Env:TOURISM_TEST_PDF_ROOT -ErrorAction SilentlyContinue
}
~~~

See [local quality checks](local_quality_checks.md) and [individual test suite commands](test_coverage_audit.md#run-each-suite).

## Deterministic CI fixtures

The ordinary dbt fixture uses synthetic 2096 data in a separate PostgreSQL 17 container. The Extended Integration fixture also provisions a disposable database and authenticated SeaweedFS. Fixture row counts differ from the business snapshot.

Run the ordinary dbt fixture from the root in Bash with Docker and Python 3.12:

~~~bash
bash scripts/ci/setup-ci-env.sh dbt
(
  set -euo pipefail
  id=$(docker run -d --rm -e POSTGRES_USER=tourism_ci_admin \
    -e POSTGRES_PASSWORD=ci-disposable-admin -e POSTGRES_DB=postgres \
    -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data postgres:17)
  trap 'docker stop "$id" >/dev/null' EXIT
  for attempt in {1..30}; do
    if docker exec "$id" pg_isready -q -h 127.0.0.1 -U tourism_ci_admin -d postgres; then break; fi
    sleep 1
  done
  python3.12 scripts/ci/run_database_check.py dbt-tests "$id"
)
~~~

For the disposable warehouse-to-lake check, run `python3.12 scripts/ci/run_extended_integration.py lake`. For the guarded PostgreSQL test, follow the disposable-container procedure with `postgres-integration` and the core environment. [CI fixture internals and commands](ci_cd_architecture.md#reproduce-locally)
