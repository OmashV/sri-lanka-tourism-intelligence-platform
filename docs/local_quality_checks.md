# Day 09 local quality checks

The local runners check Ruff linting and formatting, run core and storage tests
with coverage in their respective Python 3.12 environments, and audit the
installed Python dependencies of four environments. The default command runs all
checks. `--offline` runs Ruff and coverage, and `--audit-only` runs audits. Each
mode reports the status of every selected check and returns the first nonzero
exit code after the checks finish. Each invocation prints its own report folder
under `.quality/`, so repeated or overlapping runs can keep their results.
The [CI architecture](ci_cd_architecture.md) shows the shared runner's
`--lint-only`, `--coverage core`, `--coverage storage` and `--host-audit-only`
modes for reproducing individual GitHub Actions jobs.
Use `--airflow-audit-only` to audit the installed Python packages in the Airflow
runtime and its three embedded venvs without auditing the host venvs.

## Windows setup and execution

Run from the repository root. Create only the virtual environments you need.
The Airflow audit uses the cached `tourism-airflow:3.4.0-python3.12` image.

```powershell
py -3.12 -m venv .venv-quality
py -3.12 -m venv .venv
py -3.12 -m venv .venv-storage
py -3.12 -m venv .venv-dbt

.\.venv-quality\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt
.\.venv\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt
.\.venv-storage\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt
.\.venv-dbt\Scripts\python.exe -m pip install --upgrade -r requirements-bootstrap.txt

.\.venv-quality\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c requirements-dev.txt pytest-cov
.\.venv-storage\Scripts\python.exe -m pip install -r requirements-storage.txt -c requirements-dev.txt pytest pytest-cov
.\.venv-dbt\Scripts\python.exe -m pip install -r requirements-dbt.txt
```

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\ci\Run-QualityChecks.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\ci\Run-QualityChecks.ps1 --offline
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\ci\Run-QualityChecks.ps1 --audit-only
```

The execution-policy option is scoped to the invoked PowerShell process. Where
the local policy already permits the script, use `./scripts/ci/Run-QualityChecks.ps1`
with the same options.

## Linux setup and execution

```sh
python3.12 -m venv .venv-quality
python3.12 -m venv .venv
python3.12 -m venv .venv-storage
python3.12 -m venv .venv-dbt

.venv-quality/bin/python -m pip install --upgrade -r requirements-bootstrap.txt
.venv/bin/python -m pip install --upgrade -r requirements-bootstrap.txt
.venv-storage/bin/python -m pip install --upgrade -r requirements-bootstrap.txt
.venv-dbt/bin/python -m pip install --upgrade -r requirements-bootstrap.txt

.venv-quality/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip install -r requirements.txt -c requirements-dev.txt pytest-cov
.venv-storage/bin/python -m pip install -r requirements-storage.txt -c requirements-dev.txt pytest pytest-cov
.venv-dbt/bin/python -m pip install -r requirements-dbt.txt

sh scripts/ci/run-quality-checks.sh
sh scripts/ci/run-quality-checks.sh --offline
sh scripts/ci/run-quality-checks.sh --audit-only
```

The [test audit](test_coverage_audit.md#run-each-suite) gives the image build
command and the separate commands for the Airflow SDK, original SLTDA PDF,
dedicated PostgreSQL and disposable SeaweedFS suites. The default pytest
discovery and integration markers remain in `pytest.ini`.

## Manual checks

The Ruff commands also accept narrower paths. The coverage commands below use
the same source scopes as the runners and keep the data files separate. On
Windows, use the corresponding `Scripts/python.exe` paths and set
`$env:COVERAGE_FILE` before each pytest call.

```sh
.venv-quality/bin/python -m ruff check src tests airflow storage scripts
.venv-quality/bin/python -m ruff format --check src tests airflow storage scripts
mkdir -p .quality
COVERAGE_FILE=.quality/.coverage.core .venv/bin/python -m pytest -q -ra --cov-config=pyproject.toml --cov=src/database --cov=src/ingestion --cov=src/loading --cov-report=term-missing --cov-report=json:.quality/core-coverage.json
COVERAGE_FILE=.quality/.coverage.storage .venv-storage/bin/python -m pytest -q -ra storage/tests --cov-config=pyproject.toml --cov=src/storage --cov-report=term-missing --cov-report=json:.quality/storage-coverage.json
```

The audit reads exact package versions from each environment. The Airflow
inventory runs in an isolated, network-disabled container without host mounts.
pip-audit queries the public PyPI advisory API using those package names and
versions, with dependency resolution disabled. The four package inventories and
JSON reports are written to the printed report directory. To repeat an audit
for a saved inventory, set `REPORT_DIR` to that directory and run this command.
[pip-audit documentation](https://pypi.org/project/pip-audit/)

```sh
.venv-quality/bin/python -m pip_audit --strict --disable-pip --no-deps --vulnerability-service=pypi -r "$REPORT_DIR/core-packages.txt"
```

## Measured baseline on 15 December 2026

Ruff 0.17.7 fixed 18 import-order violations and reformatted 40 files. The final
lint and format checks passed for all 48 Python files. Coverage 7.18.0 and
pytest-cov 7.1.0 produced these Windows measurements. The combined column counts
executed lines and branches together. Coverage is measured without a minimum
threshold. The Linux runner produced the same counts and coverage in a
network-disabled container with no `data/` directory or local `.env` file.

| Suite | Lines covered | Branches covered | Combined | Tests passed |
| --- | ---: | ---: | ---: | ---: |
| Core database, ingestion and loading | 81.74% (1,504/1,840) | 68.49% (426/622) | 78.39% | 136 |
| Storage | 77.98% (687/881) | 58.66% (149/254) | 73.66% | 53 |

All 226 test cases remain accounted for. The full regression passed 225 cases,
including 19 Airflow SDK tests, 14 original PDF checks and three disposable
SeaweedFS authentication tests. The dedicated PostgreSQL test reported its
expected skip. The database connection CLI, real-report parser branches and
storage source staging have coverage gaps in the offline runs.

| Audited environment | Package records | Affected packages | Distinct package/advisory IDs |
| --- | ---: | --- | ---: |
| Core Windows venv | 37 | `pip` 24.2 | 6 |
| Storage Windows venv | 37 | `pip` 24.2 | 6 |
| dbt Windows venv | 56 | `pip` 24.2 | 6 |
| Airflow SDK image | 444 | `apache-airflow-providers-smtp` 3.2.0, `dnspython` 2.9.1, `filelock` 4.2.6, `litellm` 1.85.7, `soupsieve` 3.0.4, `tornado` 6.6 | 36 |

The Phase 1 audit returned 12 advisory records per Windows environment because
each of the six `pip` advisory IDs appeared twice. The Airflow report returned
36 records. All four baseline scans exited with status 1 and zero packages
skipped.

The Phase 1.1 follow-up in `.quality/run-oke391pj/` exited with status 0 for all
four inventories, with zero known vulnerabilities and zero packages skipped.
The updated host environments use `pip` 26.2.2 and the rebuilt Airflow image
retains Airflow 3.4.0 with seven targeted package updates. The [dependency
security audit](dependency_security_audit.md) records the before-and-after
findings, provider compatibility checks, and regression results.

The package scans cover the host venvs and the Airflow SDK. The separate pipeline,
dbt and storage venvs in the image use the same bootstrap pin and passed package
consistency checks. Container OS packages are outside the Python audit scope.
