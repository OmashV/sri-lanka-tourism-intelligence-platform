"""Exercise DAG parsing, manual scheduling, task execution and task logging."""

from datetime import datetime, timezone

from airflow.sdk import dag, task


@dag(
    dag_id="tourism_infrastructure_smoke",
    schedule=None,
    start_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    is_paused_upon_creation=True,
    tags=["infrastructure"],
)
def infrastructure_smoke():
    @task(do_xcom_push=False)
    def verify_task_execution():
        print("Tourism Airflow smoke test succeeded.")

    verify_task_execution()


smoke_dag = infrastructure_smoke()
