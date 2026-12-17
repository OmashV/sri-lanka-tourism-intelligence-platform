"""Exercise the demo DAG without a scheduler or database connection."""

import unittest
from datetime import timedelta
from unittest.mock import patch

from airflow.sdk.exceptions import ParamValidationError
from dag_loader import load_dag_module


class TestTourismFailureDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dag = load_dag_module("tourism_failure_demo").tourism_failure_demo
        cls.first = cls.dag.get_task("demonstrate_failure")
        cls.second = cls.dag.get_task("confirm_success")

    def test_manual_dag_and_retry_dependency(self):
        self.assertFalse(self.dag.timetable.can_be_scheduled)
        self.assertTrue(self.dag.is_paused_upon_creation)
        self.assertEqual(self.first.retries, 1)
        self.assertEqual(self.first.retry_delay, timedelta(seconds=15))
        self.assertEqual(self.second.upstream_task_ids, {self.first.task_id})
        self.assertEqual(self.second.trigger_rule, "all_success")

    def test_parameter_defaults_to_false_and_rejects_strings(self):
        self.assertIs(self.dag.params["should_fail"], False)
        with self.assertRaises(ParamValidationError):
            self.dag.params.get_param("should_fail").resolve("false")

    def test_success_failure_on_both_attempts_and_recovery(self):
        context = self.first.python_callable.__globals__
        for should_fail in (False, True, True, False):
            with (
                self.subTest(should_fail=should_fail),
                patch.dict(
                    context, {"get_current_context": lambda: {"params": {"should_fail": should_fail}}}
                ),
            ):
                if should_fail:
                    with self.assertRaisesRegex(RuntimeError, "Intentional demonstration failure"):
                        self.first.python_callable()
                else:
                    self.first.python_callable()
                    self.second.python_callable()


class TestTourismInfrastructureSmoke(unittest.TestCase):
    def test_manual_smoke_dag_runs_one_logging_task(self):
        dag = load_dag_module("infrastructure_smoke").smoke_dag
        self.assertEqual(dag.dag_id, "tourism_infrastructure_smoke")
        self.assertFalse(dag.timetable.can_be_scheduled)
        self.assertFalse(dag.catchup)
        self.assertTrue(dag.is_paused_upon_creation)
        self.assertEqual(dag.task_ids, ["verify_task_execution"])
        task = dag.get_task("verify_task_execution")
        self.assertFalse(task.upstream_task_ids)
        self.assertFalse(task.downstream_task_ids)
        with patch("builtins.print") as output:
            task.python_callable()
        output.assert_called_once_with("Tourism Airflow smoke test succeeded.")
