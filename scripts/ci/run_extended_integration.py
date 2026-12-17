"""Run the Airflow or isolated PostgreSQL-to-SeaweedFS integration checks."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from run_quality_checks import AIRFLOW_IMAGE, ROOT, write_summary

EXPECTED_DAGS = {
    "tourism_data_lake_pipeline",
    "tourism_failure_demo",
    "tourism_infrastructure_smoke",
    "tourism_snapshot_pipeline",
}


def check_airflow():
    container = ["docker", "run", "--rm", "-i", "--pull", "never", "--network", "none"]
    runner = Path(__file__).with_name("check_unittest_suite.py")
    subprocess.run(
        [*container, "--entrypoint", "python", AIRFLOW_IMAGE, "-", "/opt/airflow/tests", "19"],
        input=runner.read_bytes(),
        check=True,
    )
    # Airflow 3.4 requires initialized metadata even for local DAG discovery.
    discovery = """
    airflow db migrate >&2
    errors=$(airflow dags list-import-errors --local --output json)
    dags=$(airflow dags list --local --output json)
    printf '{"errors":%s,"dags":%s}\\n' "$errors" "$dags"
    """
    airflow = [
        *container,
        "-e",
        "AIRFLOW__CORE__LOAD_EXAMPLES=false",
        "-e",
        "AIRFLOW__CORE__DAGS_FOLDER=/opt/airflow/dags",
        "-e",
        "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN=sqlite:////tmp/tourism-ci-airflow.db",
        "--entrypoint",
        "bash",
        AIRFLOW_IMAGE,
        "-e",
        "-c",
        discovery,
    ]
    result = json.loads(subprocess.check_output(airflow))
    if result["errors"] != []:
        raise SystemExit(f"Airflow reported DAG import errors: {result['errors']}")
    discovered = {entry["dag_id"] for entry in result["dags"]}
    if discovered != EXPECTED_DAGS:
        raise SystemExit(f"Unexpected Airflow DAG discovery: {sorted(discovered)}")
    message = f"Airflow SDK suite passed. Discovered {len(discovered)} DAGs with zero import errors."
    print(message, flush=True)
    write_summary(f"- {message}")


def check_lake():
    project = f"tourism-ci-lake-{uuid4().hex[:12]}"
    with TemporaryDirectory(prefix="tourism-ci-lake-") as directory:
        env_file = Path(directory) / "fixture.env"
        env_file.touch()
        compose = [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "-p",
            project,
            "-f",
            "storage/integration/compose.yaml",
            "-f",
            "storage/integration/compose.e2e.yaml",
        ]
        try:
            subprocess.run(
                [*compose, "up", "-d", "--wait", "--wait-timeout", "140", "seaweedfs", "postgres"],
                cwd=ROOT,
                check=True,
            )
            subprocess.run(
                [*compose, "run", "--rm", "--no-deps", "-T", "storage-tests"],
                cwd=ROOT,
                check=True,
            )
        finally:
            subprocess.run([*compose, "down"], cwd=ROOT, check=True)
    write_summary("- Disposable SeaweedFS authentication and PostgreSQL/dbt snapshot suite passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=("airflow", "lake"))
    if parser.parse_args().suite == "airflow":
        check_airflow()
    else:
        check_lake()
