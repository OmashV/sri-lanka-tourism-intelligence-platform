# Day 09 CI/CD architecture

The [CI workflow](../.github/workflows/ci.yml) runs on pushes to `main`, pull
requests targeting `main`, and manual dispatches. `git ls-remote --symref origin HEAD`
confirmed `main` for `OmashV/sri-lanka-tourism-intelligence-platform`. Jobs run on
standard GitHub-hosted `ubuntu-24.04` runners with timeouts of 5–20 minutes.
Python jobs use 3.12. The workflow grants `contents: read`, disables credential
persistence on checkout, and cancels superseded runs for the same PR or ref.
The stable branch-protection check is **CI Gate**. The gate evaluates all seven
mandatory dependencies with `always()` and rejects failure, cancellation, skip,
or a missing result.

## Job scope

| Job | Checks |
| --- | --- |
| `quality` | `pip check` in the quality environment, then Ruff lint and formatting using `pyproject.toml` and the existing project paths. |
| `core-tests` | Default pytest discovery, including Airflow preflight checks. The process runs in a network namespace without external interfaces. Coverage covers `src/database`, `src/ingestion`, and `src/loading`. |
| `storage-tests` | `storage/tests` in its own environment and network namespace. Coverage covers `src/storage`, including the existing signing, schema, checksum and manifest tests. |
| `postgres-integration` | PostgreSQL 17 service with a new `tourism_dw_test` database owned by the restricted `tourism_dw_test_runner` login. Explicit marker and pytest options select the existing integration case. Its JUnit report must contain exactly that one passing case. |
| `dbt-tests` | A separate PostgreSQL 17 service and `tourism_dbt_ci` database. Current migrations, deterministic fixtures, `dbt debug`, `dbt parse`, `dbt build`, and expected reconciliation totals. The build report must show every enabled project model, seed, and data test succeeded. |
| `security` | Strict pip-audit against the complete installed inventories of the core, storage and dbt venvs, including transitive packages. A separate fully redacted Gitleaks check scans the reachable Git history with full checkout depth. |
| `config-validation` | actionlint for both workflows, quiet validation for six Compose combinations using fixture-only values, and static JSON and reference validation of tracked Power BI metadata. |
| `CI Gate` | Requires all seven job results to be `success`. It is the workflow's final job. |

`setup-ci-env.sh` starts each venv with the remediated pip bootstrap pin and
runs `pip check`. The dbt environment uses the same `dbt-core` 1.11.17 pin as
the Airflow image. Coverage uses `pytest-cov` and reports line, branch and
combined coverage separately. The combined baselines are **78.39% core** and
**73.66% storage**. Coverage is reported without a minimum threshold. The pytest
summary shows actual selected case outcomes. The 14 PDF cases and one PostgreSQL
case are deselected by default and excluded from the core pass count.

The workflow publishes concise step summaries. Coverage JSON and test XML are
written to the run's `.quality/` directory for same-job use or local inspection.
Routine CI runs the fast checks for every PR and push to `main`. The image
build, image inventory audits and disposable SeaweedFS checks run in the
manual workflow. Both workflows write their summaries to the GitHub job summary.
Local reports are written under `.quality/`.

## Extended integration

The [Extended Integration workflow](../.github/workflows/integration.yml) runs
only on manual dispatch. GitHub requires the workflow file on the repository’s
default branch before it accepts a dispatch. In **Actions → Extended
Integration → Run workflow**, choose the ref to validate. **Integration Gate**
must pass for that dispatch. **CI Gate** is the ordinary PR check and runs
independently of manual dispatches.
[GitHub workflow dispatch requirements](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)

| Stage | Required checks |
| --- | --- |
| Image | Build the existing security-remediated Python 3.12 Airflow image once. The same tag feeds both runtime suites and the audit. |
| Airflow | Run the 19 SDK cases without network access. Initialize temporary SQLite metadata in a disposable container, discover the four project DAGs using the installed CLI, and require zero import errors. |
| Dependencies | Audit the actual installed Python inventories in the Airflow runtime and each embedded venv (pipeline, dbt and storage). Strict auditing fails on vulnerabilities, skipped packages or unavailable results. |
| Lake | Run the three existing authentication cases and the warehouse-to-lake case. The test runner rejects skips and missing cases. |
| Integration Gate | Require the integration job to succeed. A failed, cancelled, skipped or missing result fails the gate. |

The PostgreSQL and test containers share the disposable SeaweedFS network
namespace, which has only loopback. Docker publishes no ports. The services use
memory-backed storage and a fresh Compose project name for each run. The runner
loads an empty Compose env file and mounts only the checkout paths the test
requires. The warehouse connection must match the loopback fixture URL, a
restricted database owner and a PostgreSQL 17 cluster without `tourism_dw`.

The test generates twelve synthetic partitions for 2096, applies the production
migrations, runs the production loaders and builds dbt. It archives the fixture
inputs and exports 16 warehouse relations as Parquet. It checks source lineage,
reconciliation, the published manifest inventory and schemas, and object
contents. A second upload skips every unchanged object, and the verifier must
reject a deliberately corrupted fixture object of the same length. This tests
warehouse-to-lake publication, Airflow DAG discovery and SDK behavior. Running
scheduled DAG tasks end to end and reprocessing official PDFs remain separate.
The dependency audit covers installed Python packages.

## CI database isolation

Each database job provisions its own freshly started PostgreSQL service by
container ID. The helper verifies PostgreSQL 17 and the dedicated CI admin
identity and refuses fixture provisioning if `tourism_dw` exists in the cluster.
Clients connect on loopback using the port mapped by Docker. The database
owners lack superuser, role creation, database creation, replication, inherited
roles and RLS bypass privileges. The existing loader test still verifies the
actual login and database on each connection checkout.

The dbt fixture represents the synthetic leap year **2096**. Two weather
observations cover Celsius, Fahrenheit, millimetres and inches and reconcile to
**35.4 mm** and a **30 °C** average daily high. Four arrivals rows for India and
Others reconcile to **120** in January, **150** in February and **270** year to
date. Their staged summaries link to matching PASS and WARNING audit documents.
Two synthetic reservations reconcile to **USD 275** quoted, **USD 200** realized,
**four** completed room nights and **one** cancellation. The existing dbt seed
provides five locations and the date model covers 366 days. These totals describe
the CI fixture and have no bearing on the published warehouse statistics.

## Power BI packaging

Git tracks `dashboards/powerbi/TourismIntelligence-Dashboards.pbip`. That
descriptor points to `TourismIntelligence.Report`. The referenced
`definition.pbir` and the semantic model definition are absent from the
checkout and reachable Git history. The expected definition paths are eligible
for tracking. The CI check validates the descriptor's relative path and checks
for a `definition.pbir` when a report directory is tracked. A fresh clone
currently lacks the files to open the report, validate DAX, refresh the model or
render report pages.

To package the existing report, save a copy as a PBIP in Power BI Desktop and
bring over the matching report definition and its semantic model if the report
uses a relative model reference. Preserve the path expected by the descriptor
and review connection metadata before staging the definition files. Keep
Desktop-local `.pbi/localSettings.json` and `.pbi/cache.abf` outside Git.
[Power BI Desktop project structure](https://learn.microsoft.com/en-us/power-bi/developer/projects/projects-overview)

## Action and tool pins

The GitHub API resolved both release tags to the commits below and reported
verified commit signatures.

| Official action | Release | Commit SHA |
| --- | --- | --- |
| [actions/checkout](https://github.com/actions/checkout/releases/tag/v7.0.1) | v7.0.1 | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| [actions/setup-python](https://github.com/actions/setup-python/releases/tag/v7.1.0) | v7.1.0 | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |

`install-ci-tool.sh` fetches the release archive over HTTPS and checks its
pinned SHA-256 before extracting the named binary. The hashes match the
publishers' release asset digests.

| Linux x64 CLI | SHA-256 |
| --- | --- |
| [actionlint 1.7.12](https://github.com/rhysd/actionlint/releases/tag/v1.7.12) | `8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8` |
| [Gitleaks 8.30.1](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1) | `551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb` |

## Reproduce locally

From the repository root on Linux with Python 3.12 and Docker installed:

```bash
bash scripts/ci/setup-ci-env.sh quality core storage dbt
.venv-quality/bin/python scripts/ci/run_quality_checks.py --lint-only
.venv/bin/python scripts/ci/run_quality_checks.py --coverage core
.venv-storage/bin/python scripts/ci/run_quality_checks.py --coverage storage
.venv-quality/bin/python scripts/ci/run_quality_checks.py --host-audit-only
python3.12 scripts/ci/validate_config.py compose
python3.12 scripts/ci/validate_config.py powerbi

tools=$(mktemp -d)
bash scripts/ci/install-ci-tool.sh actionlint "$tools"
"$tools/actionlint" .github/workflows/ci.yml .github/workflows/integration.yml
bash scripts/ci/install-ci-tool.sh gitleaks "$tools"
"$tools/gitleaks" git --no-banner --redact=100 --log-opts=--all .
```

On a clean Ubuntu runner, prefix the coverage commands with the same network
namespace command shown in the workflow to enforce offline execution. On
Windows, use the [local venv setup](local_quality_checks.md#windows-setup-and-execution)
and substitute each venv's `Scripts/python.exe` path.

Run each database check in its own disposable container. Docker maps container
port 5432 to an available loopback port and keeps PostgreSQL data on tmpfs.

```bash
for suite in postgres-integration dbt-tests; do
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
    python3.12 scripts/ci/run_database_check.py "$suite" "$id"
  ) || exit $?
done
```

The [PDF integration instructions](test_coverage_audit.md#original-sltda-pdf-integration)
show how to point `TOURISM_TEST_PDF_ROOT` at locally provisioned official reports
and select all 14 cases. The original PDF and live SeaweedFS checks remain
available through the existing opt-in commands.

To reproduce the manual workflow on Linux, use these commands. The Python
helpers also work from PowerShell with Docker Desktop by using Python 3.12
and the corresponding `.venv-quality/Scripts/python.exe` path for the audit.

```bash
bash scripts/ci/setup-ci-env.sh quality
docker build -f airflow/Dockerfile -t tourism-airflow:3.4.0-python3.12 .
python3.12 scripts/ci/run_extended_integration.py airflow
.venv-quality/bin/python scripts/ci/run_quality_checks.py --airflow-audit-only
python3.12 scripts/ci/run_extended_integration.py lake
```

## Phase 2 local verification

| Check | Observed result |
| --- | --- |
| Quality | `pip check` passed for all four clean Linux venvs. Ruff lint and formatting passed for 50 Python files. |
| Core | 136 passed, 15 deselected in a clean Linux container with networking disabled and without local data or `.env`. Line **81.74%**, branch **68.49%**, combined **78.39%**. All 139 original test IDs are present. |
| Storage | 53 passed in its own network-disabled Linux container. Line **77.98%**, branch **58.66%**, combined **73.66%**. |
| PostgreSQL | The mandatory integration case ran and passed against a disposable PostgreSQL 17 container. Its JUnit file contained one passing case. |
| dbt | `debug`, `parse`, and `build` passed. All 16 models, 1 seed and 92 data tests ran successfully. The synthetic 2096 totals reconciled. |
| Security | Clean Linux inventories passed strict pip-audit with zero known vulnerabilities and no skipped packages across 31 core, 35 storage, and 55 dbt packages. Gitleaks found no leaks in nine local commits. |
| Configuration | actionlint passed for `ci.yml`. Five Compose combinations validated from a copy without local `.env` or `.env.storage`. One tracked PBIP descriptor passed static checks. Its report definition is outside Git. |
| Gate | A local check of the gate step returned 0 for all-success input and 1 for failure, cancellation, skip, and missing-result inputs. |

## Extended integration local verification

| Check | Observed result |
| --- | --- |
| Airflow | All 19 SDK tests passed. The CLI discovered four DAGs and reported zero import errors. |
| Lake | Three SeaweedFS authentication cases and one end-to-end case passed. The fixture produced 16 Parquet relations, 1,830 weather facts, 12 tourism facts, 1,200 arrivals, 12 bookings and USD 603.00 of realized revenue. Full verification passed, the second upload sent zero objects, and same-length corruption was detected. |
| Shared dbt helper | The ordinary CI dbt fixture still passed its build and reconciliation. Both fixtures ran all 16 models, one seed and 92 data tests successfully. |
| Test preservation | Compared current collection with the original Git revision. All 139 original IDs remain. The six refresh and five snapshot preflight tests have identical code at their relocated paths in `airflow/tests/pipeline/`. |
| Static checks | Ruff lint and formatting passed across 54 Python files. actionlint passed for both workflows, six Compose combinations validated, and the Power BI descriptor validated with one missing report reference. |
| Gate | The shell step returned success for a successful job and failure for failed, cancelled, skipped and missing results. |
| Publish review | Gitleaks found zero leaks in reachable Git history and in the pending publishable files. Git path review found no pending credential files, caches or datasets. Production Python changes compared with the original revision are formatting and import ordering. |

The local Airflow and lake integration passes used the existing remediated
image. Its earlier runtime audit covered 444 package records with zero
findings. A fresh build resolved all four Python environments and passed
`pip check`, then Docker Desktop stopped responding while unpacking the image.
The final checks and the four-inventory audit against that replacement image
remain pending. Docker also did not confirm teardown of that retry’s disposable
stack. The workflow builds and audits its own image on the runner.

Hosted GitHub Actions status awaits the first workflow runs on GitHub.
