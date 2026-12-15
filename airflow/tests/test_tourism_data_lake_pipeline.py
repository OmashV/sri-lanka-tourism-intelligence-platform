"""Exercise Airflow's actual DAG objects without creating a task instance."""

import subprocess
import unittest
from datetime import timedelta
from unittest.mock import patch

from airflow.sdk.exceptions import AirflowFailException, ParamValidationError
from dag_loader import load_dag_module


class TestDataLakeDag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_dag_module("tourism_data_lake_pipeline")
        cls.dag = cls.module.tourism_data_lake_pipeline

    def test_import_schedule_and_graph(self):
        self.assertEqual(self.dag.dag_id, "tourism_data_lake_pipeline")
        self.assertFalse(self.dag.timetable.can_be_scheduled)
        self.assertFalse(self.dag.catchup)
        self.assertEqual(self.dag.max_active_runs, 1)
        self.assertTrue(self.dag.is_paused_upon_creation)
        chain = [
            "start",
            "validate_configuration",
            "verify_source_snapshot",
            "publish_bronze",
            "publish_silver",
            "publish_gold",
            "verify_objects",
            "publish_manifest",
            "pipeline_complete",
        ]
        self.assertEqual(set(self.dag.task_ids), set(chain))
        for index, task_id in enumerate(chain):
            task = self.dag.get_task(task_id)
            self.assertEqual(task.upstream_task_ids, {chain[index - 1]} if index else set())
            self.assertEqual(task.trigger_rule, "all_success")
            if index not in (0, len(chain) - 1):
                self.assertEqual(task.retries, 2)
                self.assertEqual(task.retry_delay, timedelta(minutes=3))
                self.assertGreater(task.execution_timeout, timedelta())
        self.assertEqual([task.task_id for task in self.dag.leaves], ["pipeline_complete"])

    def test_shared_pool_preserves_parallel_staging_and_excludes_rebuilds(self):
        warehouse = load_dag_module("tourism_snapshot_pipeline").tourism_snapshot_pipeline
        build = warehouse.get_task("dbt_build")
        prepare = self.dag.get_task("verify_source_snapshot")
        self.assertEqual((prepare.pool, prepare.pool_slots), (build.pool, build.pool_slots))
        self.assertEqual((prepare.pool, prepare.pool_slots), ("tourism_warehouse", 3))
        for dataset in ("weather", "tourism", "bookings"):
            load = warehouse.get_task(f"load_{dataset}")
            self.assertEqual((load.pool, load.pool_slots), (prepare.pool, 1))

    def test_validates_parameter_and_uses_same_workspace_key_at_runtime(self):
        self.assertEqual(dict(self.dag.params), {"year": 2025})
        year = self.dag.params.get_param("year")
        for value in (2025, 2028, 9998):
            self.assertEqual(year.resolve(value), value)
        for value in (True, "2025", 9999, 999):
            with self.assertRaises(ParamValidationError):
                year.resolve(value)
        context = {"params": {"year": 2028}, "run_id": "manual__stable"}
        keys = []
        with (
            patch.object(self.module, "get_current_context", return_value=context),
            patch("subprocess.run") as run,
        ):
            for phase in (
                "validate_configuration",
                "verify_source_snapshot",
                "publish_bronze",
                "publish_silver",
                "publish_gold",
                "verify_objects",
                "publish_manifest",
            ):
                task = self.dag.get_task(phase)
                task.python_callable(*task.op_args)
                command = run.call_args.args[0]
                self.assertEqual(
                    command[:-1],
                    [
                        "/opt/tourism/venvs/storage/bin/python",
                        "-m",
                        "src.storage.airflow_snapshot",
                        phase,
                        "--year",
                        "2028",
                        "--run-key",
                    ],
                )
                keys.append(command[-1])
            self.assertEqual(len(set(keys)), 1)
            self.assertRegex(keys[0], r"^[a-f0-9]{64}$")
            context["run_id"] = "manual__different"
            self.dag.get_task("publish_manifest").python_callable("publish_manifest", 105)
            self.assertNotEqual(run.call_args.args[0][-1], keys[0])
            context["params"]["year"] = "2028"
            with self.assertRaises(AirflowFailException):
                self.dag.get_task("verify_source_snapshot").python_callable("verify_source_snapshot", 1170)

    def test_subprocess_failures_propagate_from_verification_and_commit(self):
        context = {"params": {"year": 2025}, "run_id": "manual__failure"}
        with patch.object(self.module, "get_current_context", return_value=context):
            for phase in ("verify_objects", "publish_manifest"):
                task = self.dag.get_task(phase)
                for code, error in ((1, RuntimeError), (2, AirflowFailException)):
                    with (
                        self.subTest(phase=phase, code=code),
                        patch(
                            "subprocess.run",
                            side_effect=subprocess.CalledProcessError(code, ["private detail"]),
                        ),
                    ):
                        with self.assertRaisesRegex(error, f"exit code {code}") as raised:
                            task.python_callable(*task.op_args)
                        self.assertNotIn("private detail", str(raised.exception))
                with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("fixture", 1)):
                    with self.assertRaisesRegex(RuntimeError, "timed out"):
                        task.python_callable(*task.op_args)


if __name__ == "__main__":
    unittest.main()
