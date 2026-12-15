"""Manually replay or refresh tourism platform snapshots."""

import logging
import os
import subprocess
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

import pendulum
from airflow.providers.standard.operators.empty import EmptyOperator
from airflow.sdk import Param, dag, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException

PROJECT = Path("/opt/tourism")
PIPELINE_PYTHON = PROJECT / "venvs/pipeline/bin/python"
DBT = PROJECT / "venvs/dbt/bin/dbt"
DBT_PROJECT = PROJECT / "dbt"
ARTIFACTS = PROJECT / "artifacts/dbt"
REFRESH_ROOT = PROJECT / "refresh"
DATASETS = ("weather", "tourism", "bookings")
MODES = ("replay", "refresh")
REFRESH_DIRS = {"weather": "weather", "tourism": "tourism_v2", "bookings": "bookings"}
MIN_YEAR, MAX_YEAR = 1000, 9998
LOGGER = logging.getLogger(__name__)


def parameters():
    """Read typed runtime parameters, including when a run is triggered by API."""
    params = get_current_context()["params"]
    year, force = params["year"], params["force"]
    mode = params.get("mode", "replay")
    if type(year) is not int or not MIN_YEAR <= year <= MAX_YEAR:
        raise AirflowFailException(f"year must be an integer from {MIN_YEAR} to {MAX_YEAR}.")
    if type(force) is not bool:
        raise AirflowFailException("force must be a JSON boolean.")
    if mode not in MODES:
        raise AirflowFailException("mode must be replay or refresh.")
    return year, force, mode


def refresh_workspace():
    """Keep retries in the same workspace and separate different DAG runs."""
    run_id = get_current_context()["run_id"]
    return REFRESH_ROOT / sha256(run_id.encode("utf-8")).hexdigest()


def source_args(dataset, mode):
    if mode == "refresh":
        return ["--source-dir", (refresh_workspace() / REFRESH_DIRS[dataset]).as_posix()]
    return []


def validate_environment():
    """Confirm both subprocesses will use the same internal warehouse endpoint."""
    required = {
        "DB_HOST": "postgres",
        "DBT_HOST": "postgres",
        "DB_PORT": "5432",
        "DBT_PORT": "5432",
        "DBT_TARGET_PATH": (ARTIFACTS / "target").as_posix(),
        "DBT_LOG_PATH": (ARTIFACTS / "logs").as_posix(),
    }
    for name, expected in required.items():
        if os.environ.get(name) != expected:
            raise AirflowFailException(f"Set {name} from the Day 06 Compose scheduler configuration.")
    for pipeline, dbt in (
        ("POSTGRES_DB", "DBT_DATABASE"),
        ("POSTGRES_USER", "DBT_USER"),
        ("POSTGRES_PASSWORD", "DBT_ENV_SECRET_PASSWORD"),
    ):
        if not os.environ.get(pipeline) or os.environ[pipeline] != os.environ.get(dbt):
            raise AirflowFailException(
                f"The runtime settings {pipeline} and {dbt} must be present and match."
            )
    for executable in (PIPELINE_PYTHON, DBT):
        if not os.access(executable, os.X_OK):
            raise AirflowFailException(
                f"Missing container executable {executable}. Rebuild the Airflow image."
            )
    if not (DBT_PROJECT / "profiles.yml").is_file() or not os.access(ARTIFACTS, os.W_OK):
        raise AirflowFailException("The container needs its dbt profile and a writable artifacts directory.")


def run_command(operation, arguments, year, *, cwd=PROJECT, timeout, invalid_exit=None):
    """Stream subprocess output into the task log and fail on a nonzero exit."""
    LOGGER.info("Starting %s for reporting year %s", operation, year)
    try:
        subprocess.run(arguments, cwd=cwd, timeout=timeout, check=True)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{operation} timed out for reporting year {year}.") from None
    except subprocess.CalledProcessError as error:
        message = f"{operation} failed for reporting year {year} with exit code {error.returncode}."
        if error.returncode == invalid_exit:
            raise AirflowFailException(message) from None
        raise RuntimeError(message) from None
    LOGGER.info("Completed %s for reporting year %s", operation, year)


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=1))
def validate_configuration():
    year, force, mode = parameters()
    LOGGER.info(
        "Starting configuration validation for reporting year %s (mode=%s, force=%s)", year, mode, force
    )
    validate_environment()
    LOGGER.info("Completed configuration validation for reporting year %s", year)


@task.branch(execution_timeout=timedelta(minutes=1))
def choose_mode():
    _, _, mode = parameters()
    return "stage_refresh_reports" if mode == "refresh" else "replay_inputs"


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=5))
def stage_refresh_reports():
    year, _, _ = parameters()
    if not REFRESH_ROOT.is_dir() or not os.access(REFRESH_ROOT, os.W_OK):
        raise AirflowFailException("Refresh needs a writable /opt/tourism/refresh volume.")
    workspace = refresh_workspace()
    LOGGER.info("Refresh workspace for %s: %s", year, workspace)
    run_command(
        "stage_refresh_reports",
        [
            PIPELINE_PYTHON.as_posix(),
            "-m",
            "src.ingestion.stage_tourism_reports",
            "--year",
            str(year),
            "--output-dir",
            (workspace / "reports").as_posix(),
        ],
        year,
        timeout=270,
        invalid_exit=2,
    )


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=60))
def refresh_weather():
    year, _, _ = parameters()
    output = refresh_workspace() / REFRESH_DIRS["weather"]
    run_command(
        "refresh_weather",
        [
            PIPELINE_PYTHON.as_posix(),
            "-m",
            "src.ingestion.extract_weather",
            "--start-date",
            f"{year:04d}-01-01",
            "--end-date",
            f"{year:04d}-12-31",
            "--output-dir",
            output.as_posix(),
        ],
        year,
        timeout=3570,
    )


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=15))
def extract_refresh_tourism():
    year, _, _ = parameters()
    workspace = refresh_workspace()
    run_command(
        "extract_refresh_tourism",
        [
            PIPELINE_PYTHON.as_posix(),
            "-m",
            "src.ingestion.extract_tourism",
            "--year",
            str(year),
            "--raw-dir",
            (workspace / "reports").as_posix(),
            "--output-dir",
            (workspace / REFRESH_DIRS["tourism"]).as_posix(),
        ],
        year,
        timeout=870,
    )


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=5))
def generate_refresh_bookings():
    year, _, _ = parameters()
    workspace = refresh_workspace()
    run_command(
        "generate_refresh_bookings",
        [
            PIPELINE_PYTHON.as_posix(),
            "-m",
            "src.ingestion.generate_bookings",
            "--year",
            str(year),
            "--records",
            "10000",
            "--seed",
            "42",
            "--tourism-dir",
            (workspace / REFRESH_DIRS["tourism"]).as_posix(),
            "--output-dir",
            (workspace / REFRESH_DIRS["bookings"]).as_posix(),
        ],
        year,
        timeout=270,
    )


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=5))
def validate_dataset(dataset):
    year, _, mode = parameters()
    arguments = [PIPELINE_PYTHON.as_posix(), "-m", "src.loading.snapshot_checks", dataset, str(year)]
    run_command(
        f"validate_{dataset}", arguments + source_args(dataset, mode), year, timeout=270, invalid_exit=2
    )


@task(do_xcom_push=False, retries=2, execution_timeout=timedelta(minutes=15), pool="tourism_warehouse")
def load_dataset(dataset):
    year, force, mode = parameters()
    arguments = [
        PIPELINE_PYTHON.as_posix(),
        "-m",
        "src.loading.load_data",
        "--dataset",
        dataset,
        "--year",
        str(year),
    ]
    if force:
        arguments.append("--force")
    run_command(f"load_{dataset}", arguments + source_args(dataset, mode), year, timeout=870)


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=30))
def run_dbt(command, timeout):
    year, _, _ = parameters()
    run_command(
        f"dbt_{command}",
        [DBT.as_posix(), command, "--profiles-dir", ".", "--target", "local"],
        year,
        cwd=DBT_PROJECT,
        timeout=timeout,
    )


@task(do_xcom_push=False, retries=2, execution_timeout=timedelta(minutes=5))
def verify_warehouse():
    year, _, mode = parameters()
    arguments = [PIPELINE_PYTHON.as_posix(), "-m", "src.loading.snapshot_checks", "verify", str(year)]
    if mode == "refresh":
        arguments.append("--dynamic-only")
    run_command("verify_warehouse", arguments, year, timeout=270, invalid_exit=2)


@task(do_xcom_push=False, execution_timeout=timedelta(minutes=1))
def pipeline_complete():
    year, _, mode = parameters()
    LOGGER.info("Snapshot pipeline completed successfully for reporting year %s (mode=%s)", year, mode)


@dag(
    dag_id="tourism_snapshot_pipeline",
    schedule=None,
    start_date=pendulum.datetime(2025, 1, 1, tz="Asia/Colombo"),
    catchup=False,
    max_active_runs=1,
    is_paused_upon_creation=True,
    default_args={"retries": 0, "retry_delay": timedelta(minutes=5)},
    params={
        "year": Param(
            2025, type="integer", minimum=MIN_YEAR, maximum=MAX_YEAR, description="Snapshot reporting year."
        ),
        "force": Param(False, type="boolean", description="Reload unchanged source partitions."),
        "mode": Param(
            "replay", enum=list(MODES), type="string", description="Use validated inputs or refresh sources."
        ),
    },
    tags=["tourism", "data-engineering", "postgres", "dbt"],
)
def snapshot_pipeline():
    start = EmptyOperator(task_id="start")
    config = validate_configuration()
    route = choose_mode()
    replay = EmptyOperator(task_id="replay_inputs")
    staged_reports = stage_refresh_reports()
    weather = refresh_weather()
    tourism = extract_refresh_tourism()
    checked_tourism = validate_dataset.override(task_id="validate_refresh_tourism")("tourism")
    bookings = generate_refresh_bookings()
    ready = EmptyOperator(task_id="inputs_ready", trigger_rule="none_failed_min_one_success")
    validations = [validate_dataset.override(task_id=f"validate_{name}")(name) for name in DATASETS]
    loads = [load_dataset.override(task_id=f"load_{name}")(name) for name in DATASETS]
    debug = run_dbt.override(task_id="dbt_debug", retries=2, execution_timeout=timedelta(minutes=3))(
        "debug", 150
    )
    build = run_dbt.override(task_id="dbt_build", pool="tourism_warehouse", pool_slots=3)("build", 1770)

    start >> config >> route >> [replay, staged_reports]
    staged_reports >> weather
    staged_reports >> tourism >> checked_tourism >> bookings
    [replay, weather, bookings] >> ready >> validations
    for load in loads:
        load.set_upstream(validations)
    loads >> debug >> build >> verify_warehouse() >> pipeline_complete()


tourism_snapshot_pipeline = snapshot_pipeline()
