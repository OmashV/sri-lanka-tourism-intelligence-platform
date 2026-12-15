# Day 09 Phase 1.1 dependency security remediation

Audit date: 15 December 2026. The baseline comes from the four pip-audit JSON
reports in `.quality/run-hdr24k8j/`. Counts below use distinct package and
advisory ID pairs. The six `pip` IDs appeared twice in each host report and in
all three host environments. The baseline had 42 distinct pairs across seven
packages. GitHub supplies the severity labels and any displayed CVSS scores
except for the Apache vendor severity in the SMTP row. A dash indicates that
the source returned no numerical score.

## Before and after

The strict post-remediation run in `.quality/run-oke391pj/` exited with status
0 for all four audits. Each audit reported no known vulnerabilities and zero
skipped package records. The audit used the complete package inventories with
no advisory exceptions.

| Environment | Package records before → after | Distinct findings before → after |
| --- | ---: | ---: |
| Core Windows venv | 37 → 58 | 6 → 0 |
| Storage Windows venv | 37 → 37 | 6 → 0 |
| dbt Windows venv | 56 → 56 | 6 → 0 |
| Airflow SDK image | 444 → 444 | 36 → 0 |

The core venv already held 21 additional quality-tool packages when this
remediation began. They were absent from the saved baseline inventory and
were included in the new scan. The only version change among packages common
to the before and after host inventories was `pip`. The Airflow inventory had
exactly the seven version changes listed below, with no package additions or
removals. The tested project image is `tourism-airflow:3.4.0-python3.12`, ID
`sha256:17a134ff8aa0cad68027a7effd617af868621fa588cc284a6e4a9b073daae735`.

No advisories remain in the four scanned Python inventories as of the audit.
The package scans cover the Airflow SDK and the named host venvs. The embedded
Airflow venvs received the bootstrap fix and separate consistency checks.
Container OS vulnerabilities and deployment to running services are outside
this validation.

## Host package installer

Core, storage and dbt moved from `pip` 24.2 to `pip` 26.2.2. The quality tooling
environment received the same bootstrap version. This release supports Python
3.12 and covers the highest recorded fix, 26.2. The shared
`requirements-bootstrap.txt` pin is installed before project requirements in
new environments. [pip 26.2.2 release metadata](https://pypi.org/project/pip/26.2.2/)

| Baseline advisory | Severity | CVSS | Fixed in | Affected behavior |
| --- | --- | ---: | --- | --- |
| [PYSEC-2026-1795 / CVE-2025-8869](https://github.com/advisories/GHSA-4xh5-x5gv-qwph) | Medium | — | 25.3 | Symlink validation in fallback archive extraction |
| [PYSEC-2026-1796 / CVE-2026-1703](https://github.com/advisories/GHSA-6vgw-5pg2-w6jp) | Low | — | 26.0 | Path traversal during extraction |
| [PYSEC-2026-2875 / CVE-2026-3219](https://github.com/advisories/GHSA-58qw-9mgm-455v) | Medium | — | 26.1 | Conflicting interpretation of combined archive formats |
| [PYSEC-2026-2876 / CVE-2026-6357](https://github.com/advisories/GHSA-jp4c-xjxw-mgf9) | Medium | — | 26.1 | Untrusted functionality inclusion during installation |
| [PYSEC-2026-196 / CVE-2026-8643](https://github.com/advisories/GHSA-wf93-45jw-7689) | Medium | 8.0 | 26.1.2 | Generated console or GUI script paths escape the install target |
| [PYSEC-2026-3721 / CVE-2026-13346](https://github.com/advisories/GHSA-qwm4-qh6w-59xr) | Medium | — | 26.2 | Handling of double-encoded package index URLs |

## Airflow image

The image stays on Airflow 3.4.0 and Python 3.12. The build uses the upstream
image's bundled constraints with only the entries in
`airflow/requirements-security.txt` replaced. pip resolves the overrides with
core Airflow pinned at the image version, followed by `pip check`. The three
embedded project venvs also bootstrap pip from the shared pin. All Airflow
services continue to share the one custom image built by `airflow-init`.
[Airflow image extension guidance](https://airflow.apache.org/docs/docker-stack/build-extending.html)

| Package | Baseline | Selected | Compatibility check |
| --- | --- | --- | --- |
| `apache-airflow-providers-smtp` | 3.2.0 | 3.2.2 | Airflow 3.4.0, common-compat 1.23.0 and aiosmtplib 5.1.3 meet the provider's requirements. |
| `dnspython` | 2.9.1 | 2.9.2 | Satisfies the installed email-validator and eventlet requirements. |
| `filelock` | 4.2.6 | 4.3.0 | Satisfies the installed consumers including virtualenv and Snowflake, and the patched LiteLLM range. |
| `litellm` | 1.85.7 | 1.113.5 | Satisfies the existing Airflow package pins after updating its Google provider. The candidate has no active findings in the PyPI version response. |
| `soupsieve` | 3.0.4 | 4.0 | The 4.0 release supports Python 3.12 and satisfies Beautiful Soup's `soupsieve>=1.6.1`. |
| `tornado` | 6.6 | 6.6.1 | Within Flower's declared `>=6.5.7,<7.0.0` range. |
| `apache-airflow-providers-google` | 22.8.0 | 23.1.0 | Enables the LiteLLM fix while preserving the pinned Google AI Platform and Hugging Face versions. |

Google provider 22.8.0 activates `google-cloud-aiplatform[evaluation]`. In the
bundled AI Platform 1.164.0 release, that extra constrains LiteLLM to `<1.86.0`
on Python 3.12. The earlier fixed LiteLLM candidates 1.95.1 and 1.96.2 were also
flagged for an additional proxy privilege advisory. Dry runs with AI Platform
2.8.0 and 2.12.0 resolved their eligible LiteLLM versions only after changing
the chosen Hugging Face Hub pin to the 1.x line. The selected Google provider
23.1.0 uses the AI Platform package without the evaluation extra. Its resolver
plan retained both `google-cloud-aiplatform` 1.164.0 and `huggingface-hub` 2.4.0
and selected only the seven packages above. The provider declares the other
evaluation dependencies directly. Keeping LiteLLM explicitly installed
preserves that optional evaluator dependency without reactivating the old cap.
The project DAGs do not use Vertex AI evaluation, the removed BigQuery operator
argument, direct GKE hooks, or a LiteLLM proxy. Verify versions before adding the
AI Platform evaluation extra to future workflows.
[Google provider release notes](https://airflow.apache.org/docs/apache-airflow-providers-google/23.1.0/changelog.html)
[Additional LiteLLM advisory](https://github.com/advisories/GHSA-7hp6-4w63-5g45)

### Airflow advisory inventory

The original scanner associated `PYSEC-2026-4396` with the SMTP provider and
recommended 3.2.2. Apache assigns its alias `CVE-2026-49267` to Airflow core and
reports the core fix in 3.2.2, so the existing core 3.4.0 already contains that
fix. Apache's related provider advisory `CVE-2026-41016` covers provider releases
before 3.0.0. The provider update follows the recorded audit recommendation and
retains certificate validation. [Apache core advisory](https://lists.apache.org/thread/6v2ds757000msmjmovnnqryqzks83ps0)
[Apache provider advisory](https://lists.apache.org/thread/gb202qy5r31bgdd3d51d7s5o1jh40kc4)

| Package at baseline | Advisory | Severity | CVSS | Fixed in per baseline feed | Affected behavior |
| --- | --- | --- | ---: | --- | --- |
| `apache-airflow-providers-smtp` 3.2.0 | [PYSEC-2026-4396 / CVE-2026-49267](https://osv.dev/vulnerability/PYSEC-2026-4396) | Low | — | 3.2.2 | SMTP STARTTLS certificate validation, with the vendor attribution described above |
| `dnspython` 2.9.1 | [CVE-2026-128089](https://github.com/advisories/GHSA-vvf4-9x63-8xvv) | High | 7.5 | 2.9.2 | Excessive CPU and memory consumption when handling DNS data |
| `litellm` 1.85.7 | [PYSEC-2026-4066 / CVE-2026-84377](https://github.com/advisories/GHSA-3cv6-jpf6-8222) | Medium | 6.5 | 1.88.6, 1.89.7, 1.90.7, 1.91.5, 1.92.2, 1.93.2, 1.94.3, 1.95.1, 1.96.2 | Authenticated proxy request routing permits SSRF and upstream credential disclosure |
| `litellm` 1.85.7 | [GHSA-g5ff-637f-6q2m](https://github.com/advisories/GHSA-g5ff-637f-6q2m) | High | 8.1 | 1.95.0 | An internal proxy viewer can read local files through Vertex AI credential handling |
| `soupsieve` 3.0.4 | [CVE-2026-126190](https://github.com/advisories/GHSA-mmhr-3c5m-f64f) | High | 7.5 | 4.0.0 | Polynomial-time denial of service in descendant selector matching |
| `tornado` 6.6 | [CVE-2026-126347](https://github.com/advisories/GHSA-5cjw-f85j-cv6r) | Low | 3.1 | 6.6.1 | Open redirect when handling specially formed redirect paths |

All rows below apply to `filelock` 4.2.6. The selected 4.3.0 release includes the
4.2.12 fix and addresses the other 29 findings.

| Advisory | Severity | CVSS | Fixed in | Affected behavior |
| --- | --- | ---: | --- | --- |
| [CVE-2026-144333](https://github.com/advisories/GHSA-f65c-c2qh-wf3m) | Low | 3.3 | 4.3.0 | External claims delay a bounded strict soft-lock acquisition |
| [CVE-2026-144334](https://github.com/advisories/GHSA-fmp2-7mgr-gp5h) | Medium | 4.7 | 4.3.0 | A planted Windows path prevents private soft-lock recovery |
| [CVE-2026-144335](https://github.com/advisories/GHSA-cx2x-xp53-fq3w) | Medium | 4.7 | 4.3.0 | Failed async lock construction disables unrelated fork resets |
| [CVE-2026-144336](https://github.com/advisories/GHSA-qg3h-xpfc-449f) | Low | 3.3 | 4.3.0 | Lock database input can stall read-write lock acquisition |
| [CVE-2026-144338](https://github.com/advisories/GHSA-5qxg-3g64-7g62) | Low | 3.3 | 4.3.0 | Shared directory state can extend read-write lock timeouts |
| [CVE-2026-144339](https://github.com/advisories/GHSA-57mc-wxv7-332q) | Low | 2.5 | 4.3.0 | A Windows read-handle oplock stalls unrelated async tasks |
| [CVE-2026-144340](https://github.com/advisories/GHSA-c7vg-7rqj-fjhq) | Medium | 4.7 | 4.3.0 | Untrusted waits can stall private async lock release |
| [CVE-2026-144342](https://github.com/advisories/GHSA-jcqr-c9r9-vgjh) | Low | 2.5 | 4.3.0 | A read-only Windows account can stall strict lock acquisition |
| [CVE-2026-144349](https://github.com/advisories/GHSA-jcf5-mpj4-xfg8) | Medium | 4.4 | 4.3.0 | Read-write lock can remove unrelated empty directories |
| [CVE-2026-144350](https://github.com/advisories/GHSA-gvhc-qmqx-22pq) | Low | 3.6 | 4.3.0 | Soft lock recovery can allow overlapping holders through a live break name |
| [CVE-2026-144351](https://github.com/advisories/GHSA-69rv-9gxw-r2jh) | Low | 3.6 | 4.3.0 | Soft lock recovery can allow overlapping holders through a foreign record |
| [CVE-2026-144352](https://github.com/advisories/GHSA-v72p-9mx4-gh3c) | Low | 3.6 | 4.3.0 | Write holds can overlap with a read-only SQLite header |
| [CVE-2026-144353](https://github.com/advisories/GHSA-hjx8-83j4-9x3q) | Low | 3.3 | 4.3.0 | A leftover SQLite journal can lead to private file deletion |
| [CVE-2026-144381](https://github.com/advisories/GHSA-gqj6-5294-r46r) | Low | 3.6 | 4.3.0 | Strict soft lock can change permissions on an unrelated directory |
| [CVE-2026-144382](https://github.com/advisories/GHSA-7mx6-8qvh-pvc4) | Low | 3.6 | 4.3.0 | Linux overflow UID can cause acceptance of a foreign lock tree |
| [CVE-2026-144383](https://github.com/advisories/GHSA-8gxc-gmm5-cjc4) | Low | 3.6 | 4.3.0 | Failed async release can unlock a later holder's lock |
| [CVE-2026-144384](https://github.com/advisories/GHSA-h4mc-mqxc-5vrm) | Low | 2.5 | 4.3.0 | A foreign procfs mount can admit overlapping soft-lock holders |
| [CVE-2026-144385](https://github.com/advisories/GHSA-vggp-mrgc-7g8j) | Low | 3.6 | 4.3.0 | A SQLite WAL header race can allow overlapping write holds |
| [CVE-2026-144386](https://github.com/advisories/GHSA-x3f4-g3q6-f985) | Low | 2.5 | 4.3.0 | A soft read-write heartbeat can overwrite files after inode reuse |
| [CVE-2026-144387](https://github.com/advisories/GHSA-j77v-qg7h-37qr) | Low | 3.3 | 4.3.0 | Growth of a generation log can overrun the soft read-write timeout |
| [CVE-2026-144388](https://github.com/advisories/GHSA-8f2v-28m2-26xx) | Low | 2.5 | 4.3.0 | Temporary-directory exhaustion can expose files during lock publication |
| [CVE-2026-144389](https://github.com/advisories/GHSA-6hxh-7x44-pwfg) | Low | 2.5 | 4.3.0 | Windows read-handle oplock can prolong stale lock recovery |
| [CVE-2026-144391](https://github.com/advisories/GHSA-q5j8-xrw5-8mhf) | Low | 3.6 | 4.3.0 | A writable sentinel can allow concurrent strict and soft holds |
| [CVE-2026-144392](https://github.com/advisories/GHSA-f37p-fqrx-f498) | Low | 3.3 | 4.3.0 | Read-only oplock can extend strict lock acquisition past its timeout |
| [CVE-2026-144393](https://github.com/advisories/GHSA-jw9g-h6rh-jp8v) | Low | 2.5 | 4.3.0 | Moving a writable tree can admit competing soft read-write writers |
| [CVE-2026-144394](https://github.com/advisories/GHSA-fff3-xpx8-wvvv) | Low | 2.2 | 4.3.0 | Directory inode reuse can admit competing soft read-write writers |
| [CVE-2026-144395](https://github.com/advisories/GHSA-22wc-j8c9-7gxg) | Medium | 4.4 | 4.3.0 | A directory swap can redirect a read-write lock to another user's files |
| [CVE-2026-144403](https://github.com/advisories/GHSA-6w8w-m5rc-xhvp) | Low | 2.5 | 4.3.0 | Removing a foreign sentinel can allow strict and soft locks to overlap |
| [CVE-2026-144404](https://github.com/advisories/GHSA-qhq2-c99f-cqjv) | Low | 3.3 | 4.3.0 | Read-only Windows handles can strand strict lock claims |
| [CVE-2026-144405](https://github.com/advisories/GHSA-386w-3w6q-9c53) | Low | 2.5 | 4.2.12 | A removed Unix lock file can allow two processes to hold the same lock |

## Regression and consistency results

The host core, storage, dbt and quality venvs all passed `pip check`. The rebuilt
Airflow image passed `pip check` in the SDK and in its three embedded venvs. The
single image was built from a source-only context and tagged locally. Regression
checks used that image in disposable containers.

| Suite | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Core and Airflow preflight | 136 | 0 | 0 |
| Object storage unit | 53 | 0 | 0 |
| Airflow SDK DAGs | 19 | 0 | 0 |
| Original SLTDA PDFs | 14 | 0 | 0 |
| Disposable SeaweedFS authentication | 3 | 0 | 0 |
| Dedicated PostgreSQL | 0 | 0 | 1 |
| **Total** | **225** | **0** | **1** |

Core line and branch coverage were 81.74% and 68.49%. Storage line and branch
coverage were 77.98% and 58.66%. Ruff lint and the format check passed for all
48 Python files. Comparing collected IDs against the original suite confirmed
that all 139 original IDs remain present. The PostgreSQL integration test
reported its expected skip with the dedicated database URL unset.

The [local quality guide](local_quality_checks.md) gives the exact Windows and
Linux audit and coverage commands. Use the [test suite commands](test_coverage_audit.md#run-each-suite)
for the separate integration and DAG regressions. A Compose rebuild uses just
`airflow-init` as in the [Airflow instructions](../README.md#day-06--local-airflow).
