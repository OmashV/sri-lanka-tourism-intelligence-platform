# Day 09 test coverage and discovery audit

The original pytest configuration collected 139 tests from `tests/`. A baseline
replay produced 138 passed and one intentionally skipped PostgreSQL test in
89.56 seconds. The previous run reported the same result in 92.72 seconds.

The audit found 71 existing cases outside `tests/`. Day 06 and Day 08 had 18
Airflow SDK cases in `airflow/tests/`, and Day 06 had 11 more source and preflight
cases there with no SDK dependency. Day 08 had 42 offline cases in `storage/tests/`
using the separate boto3 and PyArrow environment. The preflight cases now live in
`airflow/tests/pipeline/` and are picked up by default pytest discovery. A single
`unittest discover` invocation in the Airflow image covers all SDK cases. That
invocation exposed an existing cold-import failure in the test guard. The shared
DAG loader initializes croniter before checking DAG imports for subprocesses and
socket connections.

| Suite | Original | Previously outside main discovery | Added | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Core and Airflow preflight | 124 | 11 | 1 | 136 | 0 | 0 |
| Airflow SDK DAGs | 0 | 18 | 1 | 19 | 0 | 0 |
| Object storage unit | 0 | 42 | 11 | 53 | 0 | 0 |
| Original SLTDA PDFs | 14 | 0 | 0 | 14 | 0 | 0 |
| Dedicated PostgreSQL | 1 | 0 | 0 | 0 | 0 | 1 |
| Disposable SeaweedFS authentication | 0 | 0 | 3 | 3 | 0 | 0 |
| **Total** | **139** | **71** | **16** | **225** | **0** | **1** |

Counts are distinct test cases across suites. The 15 integration cases
deselected by default pytest are counted in their own rows.

The Day 09 extended integration workflow adds one warehouse-to-lake case to
this baseline. It uses synthetic source files and disposable PostgreSQL and
SeaweedFS containers. The SDK, authentication and original PDF suites retain
their separate entry points. See the [manual workflow and local commands](ci_cd_architecture.md#extended-integration).

## Coverage by behavior

| Behavior | Automated coverage |
| --- | --- |
| DAG structure and dependencies | Tests import the real SDK DAGs for the Day 06 warehouse snapshot, failure demo and infrastructure smoke, plus the Day 08 lake pipeline. They check manual scheduling, dependencies, branch joins, leaf tasks, and the shared warehouse pool where applicable. |
| DAG parameter validation | SDK schema validation and callable runtime checks cover warehouse year, force and mode, lake year and workspace key, and the failure flag. |
| Airflow failure propagation | Mocked subprocess failures, exit codes and timeouts exercise the permanent and retryable exception paths. Graph assertions cover retry settings and the downstream success gates. |
| SeaweedFS authentication | The live integration rejects unsigned requests and incorrect access keys or secrets. Correct credentials initialize a disposable bucket, round-trip a test object and verify its cleanup. |
| Boto3 client configuration | Tests assert local path-style addressing, SigV4, timeout and retry settings, and proxy handling. A mocked HTTP transport captures real Botocore requests to check endpoint, signing region and credentials. |
| Local and AWS credential isolation | Local mode requires local credentials and ignores the ambient AWS token. Explicit AWS mode uses the native provider chain and ignores injected endpoint overrides. Airflow reads the local scheduler secret through its internal endpoint. All credential values in the tests are fixtures. |
| Incremental checksum uploads | In-memory S3 tests check unchanged uploads, same-size content changes, immutable keys, and conflicting metadata. |
| Parquet serialization and schema | PyArrow reads real temporary Parquet files. Tests check field order, nullability, exact decimals including `decimal256`, dates, large keys, booleans, schema mismatch and row count. A mocked PostgreSQL result exercises schema introspection and the scoped export query. |
| Snapshot manifest generation | Publication tests cover canonical ordered entries, schemas and metrics, manifest-last ordering, latest committed selection and stable Airflow run identity. |
| Snapshot integrity verification | Tests reject alternate versions, duplicate and missing entries, invalid keys, wrong buckets, inconsistent identity, corrupted object bytes and warehouse metric drift. |
| Partial publication failure | Injected upload, download and manifest-response failures exercise recovery, preservation of the prior snapshot, required verification evidence, and an idempotent commit retry. |
| Prevention of unintended AWS connections | Bucket initialization, smoke, publish, verify and all Airflow storage phases reject AWS configuration before client creation. Dry runs also avoid client creation. The explicit AWS signing test intercepts HTTP in-process. |

The gaps are live Airflow scheduler state transitions and retries, a full
warehouse-to-lake run against a disposable PostgreSQL/dbt stack, and compound
publication races or storage outages on live SeaweedFS. The PostgreSQL loader
integration remains opt-in. The audit measures discovery and behavioral test
results. Line and branch coverage percentages remain unmeasured.

## Run each suite

Run these commands from the repository root with Python 3.12. On Windows, use
`.\.venv\Scripts\python.exe` for an existing project environment or activate
that environment before using `python`.

### Core and Airflow preflight

```sh
python -m pip install --upgrade -r requirements-bootstrap.txt
python -m pip install -r requirements.txt
python -m pytest -q -ra
python -m pytest airflow/tests/pipeline -q
python -m pytest -o addopts= --collect-only -q tests
```

The second command runs the complete offline suite. The third selects only the
11 preflight cases. The last command re-enables collection of every core case,
including the integration cases. It now collects 140 cases in `tests/`, including
the new generated-PDF case. The offline suite was verified in a temporary copy
with no `data/` tree or local `.env`. Booking and loader tests already create
their datasets in temporary directories. The generated PDF test now exercises
PDFium heading extraction and pdfplumber table geometry in that same offline run.

### Airflow SDK DAGs

Build the image when needed. This image includes the current DAGs and tests.

```sh
docker build -f airflow/Dockerfile -t tourism-airflow:3.4.0-python3.12 .
docker run --rm --network none --entrypoint python tourism-airflow:3.4.0-python3.12 -m unittest discover -s /opt/airflow/tests -v
```

With an existing image, this PowerShell command uses the current local DAGs and
tests through read-only mounts. It was the command used for this audit.

```powershell
$root = (Get-Location).Path
docker run --rm --pull never --network none --mount "type=bind,source=$root/airflow/tests,target=/opt/airflow/tests,readonly" --mount "type=bind,source=$root/airflow/dags,target=/opt/airflow/dags,readonly" --entrypoint python tourism-airflow:3.4.0-python3.12 -m unittest discover -s /opt/airflow/tests -v
```

### Object storage unit tests

```powershell
python -m venv .venv-storage
.\.venv-storage\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt
.\.venv-storage\Scripts\python.exe -m pip install -r requirements-storage.txt pytest==9.2.0
.\.venv-storage\Scripts\python.exe -m pytest storage/tests -q -ra
```

Use `.venv-storage/bin/python` on Linux. This suite uses temporary files, stubbed
Botocore calls, and an in-memory S3 double.

### Original SLTDA PDF integration

```powershell
$env:TOURISM_TEST_PDF_ROOT = Join-Path (Get-Location) 'data/raw/tourism'
python -m pytest -q -ra -m pdf_integration
```

The 14 original tests validate the 12 official 2025 PDFs, annual totals, the
original table page positions, and known published discrepancies. A future
runner can provide the PDFs as a separately provisioned fixture at
`$TOURISM_TEST_PDF_ROOT/year=2025/month=MM/arrivals.pdf` (or set
`TOURISM_TEST_PDF_ROOT` in its environment). An explicitly configured fixture
root fails on missing reports. With the variable unset, the tests use the
repository's `data/raw/tourism` and report missing PDFs as skips.

### Dedicated PostgreSQL integration

```sh
python -m pytest -q -ra -m postgres_integration
```

Supply `TOURISM_TEST_DATABASE_URL` for a disposable `tourism_dw_test` database
owned by `tourism_dw_test_runner` to run the guarded test. The audit left that
variable unset and observed the expected skip. See the
[PostgreSQL test setup](../README.md#run-the-optional-postgresql-integration-test).

### Disposable SeaweedFS integration

The integration Compose project reuses the Airflow image's storage environment
and starts the pinned SeaweedFS release with temporary in-memory data, fixture
credentials, and a loopback-only network namespace shared with the test
container. Only the test module, storage source code and S3 config are mounted,
all read-only.

```sh
docker compose -p tourism-storage-auth-audit -f storage/integration/compose.yaml up --pull never --abort-on-container-exit --exit-code-from storage-tests
docker compose -p tourism-storage-auth-audit -f storage/integration/compose.yaml down
```

For a machine without the pinned SeaweedFS image cached, omit `--pull never`.
