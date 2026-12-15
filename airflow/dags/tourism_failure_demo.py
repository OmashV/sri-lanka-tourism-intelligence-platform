"""Demonstrate Airflow retries and dependency states with log-only tasks."""

import logging
from datetime import datetime, timedelta, timezone

from airflow.sdk import Param, dag, get_current_context, task

LOGGER = logging.getLogger(__name__)


@dag(
    dag_id="tourism_failure_demo",
    schedule=None,
    start_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    is_paused_upon_creation=True,
    params={
        "should_fail": Param(
            False, type="boolean", description="Fail both attempts to show retry and propagation."
        ),
    },
    tags=["demo"],
)
def failure_demo():
    @task(retries=1, retry_delay=timedelta(seconds=15), do_xcom_push=False)
    def demonstrate_failure():
        if get_current_context()["params"]["should_fail"]:
            raise RuntimeError(
                "Intentional demonstration failure. No source data or warehouse work was performed."
            )
        LOGGER.info("The demonstration task succeeded.")

    @task(trigger_rule="all_success", do_xcom_push=False)
    def confirm_success():
        LOGGER.info("The upstream task succeeded, so the dependent task ran.")

    demonstrate_failure() >> confirm_success()


tourism_failure_demo = failure_demo()
