"""Run repository quality checks in the appropriate Python environments."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / ".quality"
PYTHON_PATHS = ("src", "tests", "airflow", "storage", "scripts")
AIRFLOW_IMAGE = "tourism-airflow:3.4.0-python3.12"
PACKAGE_LIST = ("-m", "pip", "--disable-pip-version-check", "list", "--format=freeze")


def venv_python(name):
    executable = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    return str(ROOT / name / executable)


def run(label, command, **kwargs):
    print(f"\n{label}", flush=True)
    try:
        status = subprocess.run(command, cwd=ROOT, check=False, **kwargs).returncode
        return 128 - status if status < 0 else status
    except OSError as error:
        print(error, file=sys.stderr, flush=True)
        return 1


def run_coverage(reports, name, python, *args):
    report = reports / f"{name}-coverage.json"
    test_report = reports / f"{name}-tests.xml"
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env["COVERAGE_FILE"] = str(reports / f".coverage.{name}")
    status = run(
        f"{name} tests and coverage",
        [
            python,
            "-m",
            "pytest",
            "-q",
            "-ra",
            f"--basetemp={reports / (name + '-tmp')}",
            "-o",
            f"cache_dir={reports / (name + '-pytest-cache')}",
            "--cov-config=pyproject.toml",
            "--cov-report=term-missing",
            f"--cov-report=json:{report}",
            f"--junitxml={test_report}",
            *args,
        ],
        env=env,
    )
    if report.is_file() and test_report.is_file():
        totals = json.loads(report.read_text(encoding="utf-8"))["totals"]
        cases = ElementTree.parse(test_report).findall(".//testcase")
        skipped = sum(case.find("skipped") is not None for case in cases)
        failed = sum(case.find("failure") is not None or case.find("error") is not None for case in cases)
        line = totals["covered_lines"] / totals["num_statements"]
        branch = totals["covered_branches"] / totals["num_branches"]
        combined = totals["percent_covered"]
        print(f"{name} coverage — line {line:.2%}, branch {branch:.2%}, combined {combined:.2f}%.")
        write_summary(
            f"### {name} coverage\n"
            f"\nLine {line:.2%} · Branch {branch:.2%} · Combined {combined:.2f}%\n"
            f"\nJUnit selected cases — {len(cases) - failed - skipped} passed, {failed} failed, "
            f"{skipped} skipped. Deselected cases are outside these counts.\n"
        )
    elif not status:
        print(f"{name} tests did not produce both coverage and JUnit reports.", file=sys.stderr)
        return 1
    return status


def write_summary(message):
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write(f"{message}\n")


def run_audit(reports, name, inventory_command):
    inventory = reports / f"{name}-packages.txt"
    report = reports / f"{name}-audit.json"
    with inventory.open("w", encoding="utf-8") as stream:
        status = run(f"{name} package inventory", inventory_command, stdout=stream)
    if status:
        return status
    if not inventory.read_text(encoding="utf-8").strip():
        print(f"{name} package inventory is empty.", file=sys.stderr)
        return 1

    status = run(
        f"{name} dependency audit",
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--strict",
            "--no-deps",
            "--disable-pip",
            "--progress-spinner=off",
            "--vulnerability-service=pypi",
            "--timeout=10",
            "--cache-dir",
            str(OUTPUT / "pip-audit-cache"),
            "--format=json",
            "--output",
            str(report),
            "-r",
            str(inventory),
        ],
    )
    try:
        audited = json.loads(report.read_text(encoding="utf-8"))["dependencies"]
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not read the {name} audit report: {error}", file=sys.stderr, flush=True)
        return status or 1
    print(f"{len(audited)} package records in {report.relative_to(ROOT)}", flush=True)
    for package in audited:
        if "skip_reason" in package:
            print(f"{package['name']}: {package['skip_reason']}", flush=True)
            status = status or 1
        findings = {}
        for finding in package.get("vulns", []):
            findings.setdefault(finding["id"], set()).update(finding["fix_versions"])
        for identifier, versions in findings.items():
            fixes = ", ".join(sorted(versions)) or "none listed"
            print(f"{package['name']} {package['version']} {identifier} (fix: {fixes})", flush=True)
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--offline", action="store_true", help="Run lint, format checks and unit coverage only."
    )
    modes.add_argument(
        "--audit-only", action="store_true", help="Run the four Python dependency audits only."
    )
    modes.add_argument("--host-audit-only", action="store_true", help="Audit the three local runtime venvs.")
    modes.add_argument("--airflow-audit-only", action="store_true", help="Audit the built Airflow image.")
    modes.add_argument("--lint-only", action="store_true", help="Run Ruff lint and format checks only.")
    modes.add_argument("--coverage", choices=("core", "storage"), help="Run one isolated pytest suite.")
    options = parser.parse_args()
    OUTPUT.mkdir(exist_ok=True)
    reports = Path(mkdtemp(prefix="run-", dir=OUTPUT))
    print(f"Quality reports: {reports.relative_to(ROOT)}", flush=True)
    core = venv_python(".venv")
    storage = venv_python(".venv-storage")
    results = {}
    audit_only = options.audit_only or options.host_audit_only or options.airflow_audit_only
    if not (audit_only or options.coverage):
        results["Ruff lint"] = run("Ruff lint", [sys.executable, "-m", "ruff", "check", *PYTHON_PATHS])
        results["Ruff formatting"] = run(
            "Ruff formatting", [sys.executable, "-m", "ruff", "format", "--check", *PYTHON_PATHS]
        )
    all_coverage = not (audit_only or options.lint_only or options.coverage)
    if all_coverage or options.coverage == "core":
        results["Core coverage"] = run_coverage(
            reports, "core", core, "--cov=src/database", "--cov=src/ingestion", "--cov=src/loading"
        )
    if all_coverage or options.coverage == "storage":
        results["Storage coverage"] = run_coverage(
            reports, "storage", storage, "--cov=src/storage", "storage/tests"
        )

    if not (options.offline or options.lint_only or options.coverage):
        inventories = {}
        if not options.airflow_audit_only:
            inventories.update(
                core=[core, *PACKAGE_LIST],
                storage=[storage, *PACKAGE_LIST],
                dbt=[venv_python(".venv-dbt"), *PACKAGE_LIST],
            )
        if not options.host_audit_only:
            image_python = [
                "docker",
                "run",
                "--rm",
                "--pull",
                "never",
                "--network",
                "none",
                "--entrypoint",
            ]
            image_environments = {"airflow": "python"}
            if options.airflow_audit_only:
                image_environments.update(
                    (f"airflow-{name}", f"/opt/tourism/venvs/{name}/bin/python")
                    for name in ("pipeline", "dbt", "storage")
                )
            inventories.update(
                (name, [*image_python, python, AIRFLOW_IMAGE, *PACKAGE_LIST])
                for name, python in image_environments.items()
            )
        for name, command in inventories.items():
            results[f"{name} dependency audit"] = run_audit(reports, name, command)

    print("\nQuality check results", flush=True)
    for label, status in results.items():
        outcome = f"FAILED (exit {status})" if status else "PASS"
        print(f"  {outcome}  {label}", flush=True)
    if not options.coverage:
        write_summary(
            "\n".join(f"- {label} — {'failed' if status else 'passed'}" for label, status in results.items())
        )
    return next((status for status in results.values() if status), 0)


if __name__ == "__main__":
    raise SystemExit(main())
