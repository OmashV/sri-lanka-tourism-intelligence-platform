"""Exercise the actual Airflow SDK DAG without creating a run or connecting to a database."""

import os
import subprocess
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from airflow.sdk.exceptions import AirflowFailException, ParamValidationError
from dag_loader import load_dag_module


class TestSnapshotDag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_dag_module("tourism_snapshot_pipeline")
        cls.dag = cls.module.tourism_snapshot_pipeline

    def test_import_and_schedule(self):
        self.assertEqual(self.dag.dag_id, "tourism_snapshot_pipeline")
        self.assertEqual(self.dag.timezone.name, "Asia/Colombo")
        self.assertFalse(self.dag.timetable.can_be_scheduled)
        self.assertFalse(self.dag.catchup)
        self.assertTrue(self.dag.is_paused_upon_creation)
        self.assertEqual(self.dag.max_active_runs, 1)
        self.assertEqual(set(self.dag.tags), {"tourism", "data-engineering", "postgres", "dbt"})

    def test_task_ids_and_dependencies(self):
        validations = {"validate_weather", "validate_tourism", "validate_bookings"}
        loads = {"load_weather", "load_tourism", "load_bookings"}
        expected = {
            "start": set(),
            "validate_configuration": {"start"},
            "choose_mode": {"validate_configuration"},
            "replay_inputs": {"choose_mode"},
            "stage_refresh_reports": {"choose_mode"},
            "refresh_weather": {"stage_refresh_reports"},
            "extract_refresh_tourism": {"stage_refresh_reports"},
            "validate_refresh_tourism": {"extract_refresh_tourism"},
            "generate_refresh_bookings": {"validate_refresh_tourism"},
            "inputs_ready": {"replay_inputs", "refresh_weather", "generate_refresh_bookings"},
            **dict.fromkeys(validations, {"inputs_ready"}),
            **dict.fromkeys(loads, validations),
            "dbt_debug": loads,
            "dbt_build": {"dbt_debug"},
            "verify_warehouse": {"dbt_build"},
            "pipeline_complete": {"verify_warehouse"},
        }
        self.assertEqual({node.task_id: node.upstream_task_ids for node in self.dag.tasks}, expected)
        self.assertEqual(self.dag.get_task("inputs_ready").trigger_rule, "none_failed_min_one_success")
        self.assertTrue(
            all(
                node.trigger_rule == "all_success"
                for node in self.dag.tasks
                if node.task_id != "inputs_ready"
            )
        )
        self.assertEqual([node.task_id for node in self.dag.leaves], ["pipeline_complete"])

    def test_params_are_validated_at_trigger_and_runtime(self):
        self.assertEqual(dict(self.dag.params), {"year": 2025, "force": False, "mode": "replay"})
        for field, value in [
            ("year", 9999),
            ("year", "2025"),
            ("year", False),
            ("force", "false"),
            ("force", 1),
            ("mode", "download"),
            ("mode", True),
        ]:
            with self.subTest(field=field, value=value):
                with self.assertRaises(ParamValidationError):
                    self.dag.params.get_param(field).resolve(value)
                with patch.object(
                    self.module,
                    "get_current_context",
                    return_value={"params": {"year": 2025, "force": False, field: value}},
                ):
                    with self.assertRaises(AirflowFailException):
                        self.module.parameters()

    def test_retry_policy_and_timeouts(self):
        transient = {"load_weather", "load_tourism", "load_bookings", "dbt_debug", "verify_warehouse"}
        self.assertEqual({node.task_id for node in self.dag.tasks if node.retries == 2}, transient)
        for node in self.dag.tasks:
            if node.task_id not in {"start", "replay_inputs", "inputs_ready"}:
                self.assertGreater(node.execution_timeout, timedelta())
                self.assertEqual(node.retry_delay, timedelta(minutes=5))
                if node.task_id not in transient:
                    self.assertEqual(node.retries, 0)

    def test_loader_year_and_force_and_dbt_commands(self):
        for force in (False, True):
            with (
                patch.object(
                    self.module,
                    "get_current_context",
                    return_value={"params": {"year": 2028, "force": force}},
                ),
                patch("subprocess.run") as run,
            ):
                self.dag.get_task("load_tourism").python_callable("tourism")
                expected = [
                    "/opt/tourism/venvs/pipeline/bin/python",
                    "-m",
                    "src.loading.load_data",
                    "--dataset",
                    "tourism",
                    "--year",
                    "2028",
                ]
                if force:
                    expected.append("--force")
                run.assert_called_once_with(expected, cwd=self.module.PROJECT, timeout=870, check=True)
        with (
            patch.object(
                self.module, "get_current_context", return_value={"params": {"year": 2028, "force": False}}
            ),
            patch("subprocess.run") as run,
        ):
            self.dag.get_task("dbt_build").python_callable("build", 1770)
            run.assert_called_once_with(
                ["/opt/tourism/venvs/dbt/bin/dbt", "build", "--profiles-dir", ".", "--target", "local"],
                cwd=self.module.DBT_PROJECT,
                timeout=1770,
                check=True,
            )

    def test_selects_only_the_requested_branch(self):
        for overrides, chosen in [
            ({}, "replay_inputs"),
            ({"mode": "replay"}, "replay_inputs"),
            ({"mode": "refresh"}, "stage_refresh_reports"),
        ]:
            params = {"year": 2025, "force": False, **overrides}
            with (
                self.subTest(params=params),
                patch.object(self.module, "get_current_context", return_value={"params": params}),
            ):
                self.assertEqual(self.dag.get_task("choose_mode").python_callable(), chosen)

    def test_refresh_paths_are_run_scoped_and_match_for_preflight_and_loads(self):
        context = {"params": {"year": 2028, "force": True, "mode": "refresh"}, "run_id": "manual__first"}
        with (
            patch.object(self.module, "get_current_context", return_value=context),
            patch("subprocess.run") as run,
        ):
            workspace = self.module.refresh_workspace()
            self.assertEqual(workspace.parent, self.module.REFRESH_ROOT)
            for dataset, folder in self.module.REFRESH_DIRS.items():
                self.dag.get_task(f"validate_{dataset}").python_callable(dataset)
                validation = run.call_args.args[0]
                self.dag.get_task(f"load_{dataset}").python_callable(dataset)
                load = run.call_args.args[0]
                self.assertEqual(validation[-2:], ["--source-dir", (workspace / folder).as_posix()])
                self.assertEqual(load[-2:], validation[-2:])
                self.assertIn("--force", load)
            context["run_id"] = "manual__second"
            self.assertNotEqual(self.module.refresh_workspace(), workspace)

    def test_refresh_uses_supported_ingestion_arguments_and_unchanged_simulation_defaults(self):
        context = {"params": {"year": 2028, "force": False, "mode": "refresh"}, "run_id": "manual__refresh"}
        with (
            patch.object(self.module, "get_current_context", return_value=context),
            patch("subprocess.run") as run,
            patch.object(Path, "is_dir", return_value=True),
            patch("os.access", return_value=True),
        ):
            root = self.module.refresh_workspace().as_posix()
            commands = {
                "stage_refresh_reports": [
                    "src.ingestion.stage_tourism_reports",
                    "--year",
                    "2028",
                    "--output-dir",
                    f"{root}/reports",
                ],
                "refresh_weather": [
                    "src.ingestion.extract_weather",
                    "--start-date",
                    "2028-01-01",
                    "--end-date",
                    "2028-12-31",
                    "--output-dir",
                    f"{root}/weather",
                ],
                "extract_refresh_tourism": [
                    "src.ingestion.extract_tourism",
                    "--year",
                    "2028",
                    "--raw-dir",
                    f"{root}/reports",
                    "--output-dir",
                    f"{root}/tourism_v2",
                ],
                "generate_refresh_bookings": [
                    "src.ingestion.generate_bookings",
                    "--year",
                    "2028",
                    "--records",
                    "10000",
                    "--seed",
                    "42",
                    "--tourism-dir",
                    f"{root}/tourism_v2",
                    "--output-dir",
                    f"{root}/bookings",
                ],
            }
            for task_id, arguments in commands.items():
                with self.subTest(task=task_id):
                    self.dag.get_task(task_id).python_callable()
                    self.assertEqual(
                        run.call_args.args[0], [self.module.PIPELINE_PYTHON.as_posix(), "-m", *arguments]
                    )

    def test_reconciliation_uses_the_frozen_reference_only_for_replay(self):
        for mode in self.module.MODES:
            params = {"params": {"year": 2025, "force": False, "mode": mode}}
            with (
                self.subTest(mode=mode),
                patch.object(self.module, "get_current_context", return_value=params),
                patch("subprocess.run") as run,
            ):
                self.dag.get_task("verify_warehouse").python_callable()
                self.assertEqual("--dynamic-only" in run.call_args.args[0], mode == "refresh")

    def test_nonzero_exit_fails_task_and_permanent_failure_is_not_retried(self):
        params = {"params": {"year": 2025, "force": False}, "run_id": "manual__failure_fixture"}
        with patch.object(self.module, "get_current_context", return_value=params):
            for task_id, args, exit_code, error in [
                ("load_weather", ("weather",), 1, RuntimeError),
                ("dbt_build", ("build", 1770), 1, RuntimeError),
                ("validate_bookings", ("bookings",), 2, AirflowFailException),
                ("verify_warehouse", (), 1, RuntimeError),
                ("verify_warehouse", (), 2, AirflowFailException),
                ("generate_refresh_bookings", (), 1, RuntimeError),
            ]:
                with self.subTest(task=task_id, exit_code=exit_code):
                    with patch(
                        "subprocess.run", side_effect=subprocess.CalledProcessError(exit_code, ["fixture"])
                    ):
                        with self.assertRaisesRegex(error, f"exit code {exit_code}"):
                            self.dag.get_task(task_id).python_callable(*args)
            with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("fixture", 1)):
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    self.dag.get_task("load_weather").python_callable("weather")

    def test_configuration_requires_matching_internal_database_settings(self):
        settings = {
            "DB_HOST": "postgres",
            "DB_PORT": "5432",
            "DBT_HOST": "postgres",
            "DBT_PORT": "5432",
            "DBT_TARGET_PATH": "/opt/tourism/artifacts/dbt/target",
            "DBT_LOG_PATH": "/opt/tourism/artifacts/dbt/logs",
            "POSTGRES_DB": "fixture",
            "DBT_DATABASE": "fixture",
            "POSTGRES_USER": "fixture_user",
            "DBT_USER": "fixture_user",
            "POSTGRES_PASSWORD": "fixture-password",
            "DBT_ENV_SECRET_PASSWORD": "fixture-password",
        }
        with (
            patch("os.access", return_value=True),
            patch.object(Path, "is_file", return_value=True),
            patch.dict(os.environ, settings, clear=True),
        ):
            self.module.validate_environment()
            for field, value in [
                ("DB_HOST", "127.0.0.1"),
                ("DBT_HOST", "localhost"),
                ("DB_PORT", "5434"),
                ("DBT_PORT", "5434"),
                ("DBT_ENV_SECRET_PASSWORD", "other-fixture-password"),
            ]:
                with self.subTest(field=field), patch.dict(os.environ, {field: value}):
                    with self.assertRaisesRegex(AirflowFailException, field) as error:
                        self.module.validate_environment()
                    self.assertNotIn("fixture-password", str(error.exception))


if __name__ == "__main__":
    unittest.main()
