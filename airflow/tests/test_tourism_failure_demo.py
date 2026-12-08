"""Exercise the demo DAG without a scheduler or database connection."""

import runpy
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from airflow.sdk.exceptions import ParamValidationError


class TestTourismFailureDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "dags/tourism_failure_demo.py"
        cls.dag = runpy.run_path(str(path))["tourism_failure_demo"]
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
            with self.subTest(should_fail=should_fail), patch.dict(
                context, {"get_current_context": lambda: {"params": {"should_fail": should_fail}}}
            ):
                if should_fail:
                    with self.assertRaisesRegex(RuntimeError, "Intentional demonstration failure"):
                        self.first.python_callable()
                else:
                    self.first.python_callable()
                    self.second.python_callable()
