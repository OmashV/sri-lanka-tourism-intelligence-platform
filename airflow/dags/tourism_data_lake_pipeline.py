"""Manually publish a verified tourism data lake snapshot to local SeaweedFS."""

import subprocess
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

import pendulum
from airflow.providers.standard.operators.empty import EmptyOperator
from airflow.sdk import Param, dag, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException

PROJECT = Path("/opt/tourism")
STORAGE_PYTHON = PROJECT / "venvs/storage/bin/python"
DAG_ID = "tourism_data_lake_pipeline"
MIN_YEAR, MAX_YEAR = 1000, 9998


@task(do_xcom_push=False)
def storage_phase(phase: str, timeout: int) -> None:
    context = get_current_context()
    year = context["params"]["year"]
    if type(year) is not int or not MIN_YEAR <= year <= MAX_YEAR:
        raise AirflowFailException(f"year must be an integer from {MIN_YEAR} to {MAX_YEAR}.")
    run_key = sha256(f"{DAG_ID}/{context['run_id']}".encode("utf-8")).hexdigest()
    command = [
        STORAGE_PYTHON.as_posix(),
        "-m",
        "src.storage.airflow_snapshot",
        phase,
        "--year",
        str(year),
        "--run-key",
        run_key,
    ]
    try:
        subprocess.run(command, cwd=PROJECT, timeout=timeout, check=True)
    except FileNotFoundError:
        raise AirflowFailException(
            "The isolated storage interpreter is missing. Rebuild the Airflow image."
        ) from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{phase} timed out for reporting year {year}.") from None
    except subprocess.CalledProcessError as error:
        message = f"{phase} failed for reporting year {year} with exit code {error.returncode}."
        if error.returncode == 2:
            raise AirflowFailException(message) from None
        raise RuntimeError(message) from None


@dag(
    dag_id=DAG_ID,
    schedule=None,
    start_date=pendulum.datetime(2025, 1, 1, tz="Asia/Colombo"),
    catchup=False,
    max_active_runs=1,
    is_paused_upon_creation=True,
    params={
        "year": Param(2025, type="integer", minimum=MIN_YEAR, maximum=MAX_YEAR, description="Reporting year.")
    },
    default_args={"retries": 2, "retry_delay": timedelta(minutes=3)},
    tags=["tourism", "data-engineering", "seaweedfs"],
)
def data_lake_pipeline():
    start = EmptyOperator(task_id="start", retries=0)
    config = storage_phase.override(task_id="validate_configuration", execution_timeout=timedelta(minutes=1))(
        "validate_configuration",
        45,
    )
    prepare = storage_phase.override(
        task_id="verify_source_snapshot",
        execution_timeout=timedelta(minutes=20),
        pool="tourism_warehouse",
        pool_slots=3,
    )("verify_source_snapshot", 1170)
    bronze, silver, gold = [
        storage_phase.override(task_id=phase, execution_timeout=timedelta(minutes=15))(phase, 870)
        for phase in ("publish_bronze", "publish_silver", "publish_gold")
    ]
    verify = storage_phase.override(task_id="verify_objects", execution_timeout=timedelta(minutes=15))(
        "verify_objects",
        870,
    )
    commit = storage_phase.override(task_id="publish_manifest", execution_timeout=timedelta(minutes=2))(
        "publish_manifest",
        105,
    )
    complete = EmptyOperator(task_id="pipeline_complete", retries=0)
    start >> config >> prepare >> bronze >> silver >> gold >> verify >> commit >> complete


tourism_data_lake_pipeline = data_lake_pipeline()
