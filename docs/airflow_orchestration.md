# Day 06 snapshot orchestration

`tourism_snapshot_pipeline` replays or refreshes source files through the
existing Day 04 loaders and Day 05 dbt project. The [Day 06 README instructions](../README.md#day-06--local-airflow)
set up the Airflow Compose services. Rebuild the image after DAG or code
changes and ensure the existing warehouse service is running in the same
Compose project.

## Task dependencies

```mermaid
flowchart TD
    start --> validate_configuration
    validate_configuration --> choose_mode
    choose_mode --> replay_inputs & stage_refresh_reports
    stage_refresh_reports --> refresh_weather & extract_refresh_tourism
    extract_refresh_tourism --> validate_refresh_tourism --> generate_refresh_bookings
    replay_inputs & refresh_weather & generate_refresh_bookings --> inputs_ready
    inputs_ready --> validate_weather & validate_tourism & validate_bookings
    validate_weather & validate_tourism & validate_bookings --> load_weather & load_tourism & load_bookings
    load_weather & load_tourism & load_bookings --> dbt_debug
    dbt_debug --> dbt_build --> verify_warehouse --> pipeline_complete
```

The DAG starts paused, has no schedule or catchup, and allows one active run
across both modes. `inputs_ready` allows the unused branch to be skipped and
blocks loading when any selected branch fails.
Its fixed start date is midnight on 1 January 2025 in Asia/Colombo. Weather,
tourism and booking validations run in parallel. After all three pass, the
load tasks can run in parallel because they write separate staging tables.
The existing loader advisory locks serialize competing loads of the same
partition. This is the only warehouse-writing Airflow DAG. Run manual warehouse
loads or dbt separately from it so they do not overlap a replay.

## Trigger the DAG

In the Airflow UI, select `tourism_snapshot_pipeline`, unpause it and choose
**Trigger**. The form accepts an integer `year` from `1000` through `9998`, a
`mode` of `replay` or `refresh`, and a boolean `force`. The defaults are
`2025`, `replay`, and `false`. Use `force=true` to replace even unchanged
partitions through the existing loader.

From the repository root in PowerShell, use the same `$airflowCompose` arguments
and secret setup as the README. The default trigger needs no JSON argument.

```powershell
docker compose @airflowCompose exec -T airflow-scheduler airflow dags unpause tourism_snapshot_pipeline
docker compose @airflowCompose exec -T airflow-scheduler airflow dags trigger tourism_snapshot_pipeline
```

For a custom trigger, pipe JSON into the container so PowerShell preserves
its quoting. Change the values as needed. The following example forces a reload
of the 2025 snapshot.

```powershell
$parameters = @{ year = 2025; mode = 'replay'; force = $true } | ConvertTo-Json -Compress
$parameters | docker compose @airflowCompose exec -T airflow-scheduler python -c 'import os, sys; os.execvp(sys.argv[1], sys.argv[1:] + [sys.stdin.read()])' airflow dags trigger tourism_snapshot_pipeline --conf
```

## Source refresh requirements

Refresh stages all 12 original `arrivals.pdf` files from the read-only
`data/raw/tourism/year=YYYY/month=MM/` mount. The repository has no SLTDA
downloader. Supply the official PDFs before triggering. A missing report
fails the branch and lists the missing partitions before weather acquisition
or warehouse loading begins. The extractor still enforces existing quality
and quarantine rules. The project’s reviewed warning list still determines
which tourism partitions may proceed.

Set `mode=refresh` in the UI or use `mode = 'refresh'` in the PowerShell example.
Open-Meteo fetches a complete calendar year for each configured destination, so
choose a year with full published coverage. Booking generation starts only
after tourism extraction and validation succeed. It uses 10,000 records,
seed `42`, and the existing simulation configuration and reference date rule.

The scheduler stores staged PDFs, extracted weather and tourism, and generated
bookings under `/opt/tourism/refresh/` on the `airflow_refresh_data` volume.
Each run has its own directory. The validators and loaders receive the same
dataset roots. Retrying a task in the same run uses that run's workspace. New
runs get new workspaces, with lineage recorded by the loader. As a result, a
new refresh can reload identical input bytes under a different source path.
The named volume retains run files for diagnosis. The two Windows dataset
mounts stay read-only, and replay continues to use their default paths.

## Validation and logs

- The scheduler supplies both the pipeline and dbt with `postgres:5432`.
  `validate_configuration` checks that the endpoint, credentials and artifact
  paths agree without printing their values.
- Preflight opens the approved datasets read-only and reuses the loaders'
  snapshot validation. Weather requires every day of every month at each
  configured location and checks the units accepted by Silver. Tourism
  requires twelve complete partitions and accepts reviewed warnings. Bookings
  require the year metadata, a file for every declared month, all twelve
  months and catalog destinations from `config/locations.json`. Months with
  zero bookings can use header-only CSVs.
- Load tasks run `src.loading.load_data` in the isolated pipeline environment.
  Task logs include the reporting year and the loader's partition outcomes and
  row counts. Database audit history remains in `audit.pipeline_runs` and
  `audit.partition_loads`. An unchanged rerun normally records `SKIPPED`.
- The isolated dbt environment runs `debug` then `build` on the `local` target.
  dbt runs its existing tests with their configured severities. Artifacts and
  logs go to the named volume mounted at `/opt/tourism/artifacts`.
- Verification runs in a read-only, repeatable-read PostgreSQL transaction.
  It compares staging with Gold for the selected year, checks dimensions and
  fact keys, and reconciles monthly tourism counts and booking metrics with
  the marts. The original 2025 references still apply to 2025 replay. Refresh
  reconciles the newly validated counts and totals instead of comparing them to
  the frozen snapshot. Published tourism percentage and YTD disagreements do
  not count as reconciliation failures.

## Retries and recovery

The load tasks, `dbt_debug`, and `verify_warehouse` have two retries five
minutes apart. A transient warehouse connection error can retry. Invalid
input and a failed reconciliation end the task immediately. `dbt_build`
fails immediately on a nonzero exit so model and test failures are visible
without automatically rebuilding. Subprocesses and tasks have time limits.
`pipeline_complete` runs only after every upstream check succeeds.

Open the first failed task log in Airflow and check the corresponding audit
rows for load failures. Correct the reported issue and trigger a new run to
repeat preflight. Load transactions commit by partition, so successfully
committed partitions can be skipped on a rerun with `force=false`. Keep the
source files stable for the duration of a run. A failed dbt build can leave
some models refreshed. Rerun the DAG after correcting the model or data issue
and confirm `verify_warehouse` succeeds before using the refreshed marts.

## Isolated tests

Run the Airflow SDK tests using the Airflow image and the preflight tests using
the pipeline environment in that same image. These test commands use mock
subprocesses and database connections. `--no-deps` skips starting service
dependencies, and `airflow-init` supplies a service definition without the
scheduler's warehouse credentials or source mounts.

```powershell
docker compose @airflowCompose run --rm --no-deps --entrypoint python airflow-init -m unittest discover -s /opt/airflow/tests -p test_tourism_snapshot_pipeline.py -v
docker compose @airflowCompose run --rm --no-deps --entrypoint /opt/tourism/venvs/pipeline/bin/python airflow-init -m unittest discover -s /opt/airflow/tests -p test_snapshot_checks.py -v
docker compose @airflowCompose run --rm --no-deps --entrypoint /opt/tourism/venvs/pipeline/bin/python airflow-init -m unittest discover -s /opt/airflow/tests -p test_refresh_inputs.py -v
```

The existing Windows `pytest tests/` command remains independent of Airflow.

## Day 08 data lake orchestration

Use the [Day 08 startup instructions](../README.md#publish-through-airflow) to
start the optional SeaweedFS overlay and prepare the three buckets. The
scheduler runs storage commands in `/opt/tourism/venvs/storage` and reads
`.env.storage` through a scheduler-only Compose secret. The source dataset
mounts stay read-only. Unpause `tourism_data_lake_pipeline` and select **Trigger**
in the UI. The `year` parameter accepts integers from `1000` to `9998` and
defaults to `2025`.

```mermaid
flowchart TD
    start --> validate_configuration --> verify_source_snapshot
    verify_source_snapshot --> publish_bronze --> publish_silver --> publish_gold
    publish_gold --> verify_objects --> publish_manifest --> pipeline_complete
```

### Warehouse coordination and consistency

The `tourism_warehouse` pool lets the three staging loaders run in parallel
at one slot each. A dbt build or lake export occupies all three slots. During
export, PostgreSQL holds relation locks in one read-only, repeatable-read
transaction so dbt cannot swap the selected relations. The export compares
row load timestamps across Silver and Gold to catch staged inputs that are
waiting for a rebuild. Run manual warehouse rebuilds outside this workflow
after active warehouse and lake export tasks finish. [Airflow pools](https://airflow.apache.org/docs/apache-airflow/3.4.0/administration-and-deployment/pools.html)

Each run receives a snapshot ID and a directory on `airflow_lake_runs` at
`/opt/tourism/lake`. The source copies, Parquet exports and upload plan become
available to later tasks as one prepared directory. Each upload uses only its
tier's entries. Verification downloads all planned objects and records proof
for that exact plan before the manifest task can run. A retry after an
uncertain manifest write succeeds only if the stored manifest matches the
saved copy. The volume retains prepared files for task recovery.

### Retries and optional chaining

Storage tasks allow two retries, three minutes apart, for service failures or
timeouts. Invalid parameters, missing setup and invalid source data fail immediately. To retry
an upload after fixing local connectivity, clear the failed task and its
downstream tasks in the same run. They reuse its snapshot ID and prepared
objects. Trigger a new run after changing inputs so it prepares a new
snapshot. A failed upload or verification leaves the final task in an
upstream-failed state and preserves previously committed snapshots.

After a standalone lake run succeeds, you can trigger the lake DAG with the
same reporting year after `tourism_snapshot_pipeline` succeeds in
`mode=replay`. For automatic chaining, attach the Standard provider's
`TriggerDagRunOperator` downstream of the warehouse DAG's
`pipeline_complete`, with an all-success dependency and a replay-only
condition. Set `trigger_dag_id="tourism_data_lake_pipeline"` and pass
`conf={"year": <reporting year>}` as an integer. If templating the year, enable
native template rendering on the warehouse DAG. Leave the child DAG
unpaused. The replay condition matters because refresh mode writes to its
own run directory and the lake DAG reads the configured replay mounts.
The shipped DAGs have no automatic trigger.

Run the DAG import and dependency tests in the core Airflow environment.
They mock subprocess execution and reject network connections during import.

```powershell
docker compose @lakeCompose run --rm --no-deps --entrypoint python airflow-init -m unittest discover -s /opt/airflow/tests -p test_tourism_data_lake_pipeline.py -v
```
