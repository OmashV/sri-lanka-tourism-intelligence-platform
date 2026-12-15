"""Run warehouse checks against a dedicated disposable PostgreSQL 17 container."""

import argparse
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import mkdtemp
from xml.etree import ElementTree

from run_quality_checks import OUTPUT, ROOT, venv_python, write_summary

CI_ADMIN = "tourism_ci_admin"
CI_PASSWORD = "ci-disposable-runner"
POSTGRES_TEST = "test_postgresql_migrations_and_loading_in_separate_database"


def psql(container, database, role, statement):
    subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "psql",
            "-X",
            "-w",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            role,
            "-d",
            database,
        ],
        check=True,
        input=statement,
        encoding="utf-8",
    )


def provision(container, database, role):
    if not re.fullmatch(r"[0-9a-f]{64}", container):
        raise SystemExit("Provide the full ID of the disposable CI PostgreSQL container.")
    bindings = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True)
    port = re.search(r"^(?:0\.0\.0\.0|127\.0\.0\.1):([0-9]+)$", bindings, re.MULTILINE)
    if port is None:
        raise SystemExit("The disposable PostgreSQL container needs an IPv4 host port.")
    psql(
        container,
        "postgres",
        CI_ADMIN,
        f"""
        DO $$ BEGIN
            IF current_user <> '{CI_ADMIN}' OR current_database() <> 'postgres'
                OR current_setting('server_version_num')::int / 10000 <> 17
                OR EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = 'tourism_dw') THEN
                RAISE EXCEPTION 'Expected a disposable CI PostgreSQL 17 cluster';
            END IF;
        END $$;
        CREATE ROLE {role} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE
            NOREPLICATION NOBYPASSRLS PASSWORD '{CI_PASSWORD}';
        CREATE DATABASE {database} OWNER {role};
    """,
    )
    return port.group(1)


def run_postgres(container, reports):
    database, role = "tourism_dw_test", "tourism_dw_test_runner"
    port = provision(container, database, role)
    results = reports / "postgres-tests.xml"
    env = {
        **os.environ,
        "PYTEST_ADDOPTS": "",
        "TOURISM_TEST_DATABASE_URL": f"postgresql+psycopg://{role}:{CI_PASSWORD}@127.0.0.1:{port}/{database}",
    }
    subprocess.run(
        [
            venv_python(".venv"),
            "-m",
            "pytest",
            "-q",
            "-ra",
            "-o",
            "addopts=",
            "-m",
            "postgres_integration",
            f"--junitxml={results}",
            f"--basetemp={reports / 'pytest-tmp'}",
            "-o",
            f"cache_dir={reports / 'pytest-cache'}",
            "tests/test_loading.py",
        ],
        cwd=ROOT,
        env=env,
        check=True,
    )
    cases = ElementTree.parse(results).findall(".//testcase")
    if (
        len(cases) != 1
        or cases[0].get("name") != POSTGRES_TEST
        or any(element.tag in {"failure", "error", "skipped"} for element in cases[0])
    ):
        raise SystemExit("The mandatory PostgreSQL integration case must run and pass exactly once.")
    write_summary("- PostgreSQL integration — 1 passed against the restricted disposable database.")


def check_dbt_results(target):
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    results = json.loads((target / "run_results.json").read_text(encoding="utf-8"))["results"]
    expected = {
        node_id: node["resource_type"]
        for node_id, node in manifest["nodes"].items()
        if node["package_name"] == "tourism_intelligence"
        and node["resource_type"] in {"model", "seed", "test"}
    }
    actual = {row["unique_id"]: row["status"] for row in results}
    counts = Counter(expected.values())
    if (
        set(counts) != {"model", "seed", "test"}
        or len(results) != len(expected)
        or actual
        != {node_id: ("pass" if kind == "test" else "success") for node_id, kind in expected.items()}
    ):
        raise SystemExit("dbt must successfully execute every enabled project model, seed and data test.")
    return counts


def build_dbt(dbt, project, reports, *, port, role, database, password, commands=("build",)):
    target = reports / "target"
    env = {
        **os.environ,
        "DBT_HOST": "127.0.0.1",
        "DBT_PORT": port,
        "DBT_USER": role,
        "DBT_DATABASE": database,
        "DBT_ENV_SECRET_PASSWORD": password,
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
        "DBT_LOG_PATH": str(reports / "logs"),
        "DBT_TARGET_PATH": str(target),
    }
    for command in commands:
        subprocess.run(
            [
                str(dbt),
                "--no-use-colors",
                command,
                "--project-dir",
                str(project),
                "--profiles-dir",
                str(project),
                "--target",
                "local",
            ],
            env=env,
            check=True,
        )
    return check_dbt_results(target)


def run_dbt(container, reports):
    database, role = "tourism_dbt_ci", "tourism_dbt_ci_runner"
    port = provision(container, database, role)
    for migration in sorted((ROOT / "sql" / "migrations").glob("*.sql")):
        psql(container, database, role, migration.read_text(encoding="utf-8"))
    fixtures = ROOT / "scripts" / "ci"
    psql(container, database, role, (fixtures / "dbt-fixtures.sql").read_text(encoding="utf-8"))
    dbt = Path(venv_python(".venv-dbt")).with_name("dbt.exe" if os.name == "nt" else "dbt")
    counts = build_dbt(
        dbt,
        ROOT / "dbt",
        reports,
        port=port,
        role=role,
        database=database,
        password=CI_PASSWORD,
        commands=("debug", "parse", "build"),
    )
    psql(container, database, role, (fixtures / "dbt-fixture-checks.sql").read_text(encoding="utf-8"))
    write_summary(
        f"- dbt — {counts['model']} models, {counts['seed']} seed and {counts['test']} data tests passed. "
        "Synthetic 2096 reconciliation passed."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=("postgres-integration", "dbt-tests"))
    parser.add_argument("container", help="full ID from the CI service or a fresh local Docker container")
    arguments = parser.parse_args()
    OUTPUT.mkdir(exist_ok=True)
    reports = Path(mkdtemp(prefix=f"{arguments.suite}-", dir=OUTPUT))
    print(f"Reports in {reports.relative_to(ROOT)}", flush=True)
    check = run_postgres if arguments.suite == "postgres-integration" else run_dbt
    check(arguments.container, reports)


if __name__ == "__main__":
    main()
