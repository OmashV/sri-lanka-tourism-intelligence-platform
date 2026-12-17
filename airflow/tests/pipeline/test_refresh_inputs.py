"""Test refresh source handling with temporary directories and mocked services."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from src.ingestion import extract_tourism, extract_weather, stage_tourism_reports
from src.loading import load_data, snapshot_checks


class TestRefreshInputs(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "supplied"
        self.output = self.root / "refresh"

    def make_reports(self, months):
        for month in months:
            report = self.source / f"year=2025/month={month:02d}/arrivals.pdf"
            report.parent.mkdir(parents=True)
            report.write_bytes(f"Report fixture {month}".encode())

    def test_missing_report_fails_before_copying(self):
        self.make_reports(range(1, 12))
        with self.assertRaisesRegex(ValueError, "year=2025/month=12/arrivals.pdf"):
            stage_tourism_reports.stage_reports(2025, self.output, source_dir=self.source)
        self.assertFalse(self.output.exists())

    def test_staging_refuses_legacy_paths_before_file_discovery(self):
        legacy = stage_tourism_reports.LEGACY_TOURISM_DIR
        with patch.object(Path, "is_file", side_effect=AssertionError("Unexpected file discovery")):
            with self.assertRaisesRegex(ValueError, "legacy"):
                stage_tourism_reports.stage_reports(2025, self.output, source_dir=legacy)
            with self.assertRaisesRegex(ValueError, "legacy"):
                stage_tourism_reports.stage_reports(2025, legacy, source_dir=self.source)

    def test_all_original_reports_are_copied_without_source_changes(self):
        self.make_reports(range(1, 13))
        original = {path.relative_to(self.source): path.read_bytes() for path in self.source.rglob("*.pdf")}
        self.assertEqual(stage_tourism_reports.stage_reports(2025, self.output, source_dir=self.source), 12)
        for root in self.source, self.output:
            self.assertEqual(
                {path.relative_to(root): path.read_bytes() for path in root.rglob("*.pdf")}, original
            )

    def test_extraction_clis_pass_explicit_roots_to_the_existing_implementations(self):
        with (
            patch.object(extract_weather, "create_session"),
            patch.object(extract_weather, "run_ingestion", return_value=0) as ingest,
        ):
            result = extract_weather.main(
                ["--start-date", "2025-01-01", "--end-date", "2025-12-31", "--output-dir", str(self.output)]
            )
        self.assertEqual(result, 0)
        self.assertEqual(ingest.call_args.args[-1], self.output)
        with (
            patch.object(extract_tourism, "discover_reports", return_value=[object()]) as discover,
            patch.object(extract_tourism, "process_partition", return_value=extract_tourism.Severity.PASS),
        ):
            result = extract_tourism.main(
                ["--year", "2025", "--raw-dir", str(self.source), "--output-dir", str(self.output)]
            )
        self.assertEqual(result, 0)
        discover.assert_called_once_with(self.source, 2025, None, self.output)

    def test_preflight_and_loader_dispatch_to_the_same_explicit_root_for_each_dataset(self):
        for dataset in load_data.DISCOVERY:
            finder = MagicMock(return_value=[])
            with (
                self.subTest(dataset=dataset),
                patch.dict(load_data.DISCOVERY, {dataset: finder}),
                patch.object(load_data, "get_engine"),
                patch.object(load_data, "load_tables"),
                patch.object(load_data, "run_loading", return_value=0) as run_loading,
            ):
                snapshot_checks.validate_snapshot(dataset, 2025, set(), self.output)
                self.assertEqual(
                    load_data.main(
                        ["--dataset", dataset, "--year", "2025", "--source-dir", str(self.output)]
                    ),
                    0,
                )
                run_loading.call_args.args[4][dataset](2025)
                self.assertEqual(
                    [call.kwargs for call in finder.call_args_list],
                    [{"root": self.output}, {"root": self.output}],
                )

    def test_warehouse_verification_keeps_the_fixed_2025_baseline_for_replay(self):
        engine = MagicMock()
        connection = engine.begin.return_value.__enter__.return_value
        connection.execute.return_value.mappings.return_value.all.return_value = [
            {"metric": "fixture", "staged": 1, "gold": 1, "expected": None, "passed": True},
        ]
        with patch.object(snapshot_checks, "get_engine", return_value=engine):
            snapshot_checks.verify_warehouse(2025, {"ella"})
            snapshot_checks.verify_warehouse(2025, {"ella"}, frozen_reference=False)
            snapshot_checks.verify_warehouse(2026, {"ella"})
        self.assertEqual(
            [call.args[1]["check_reference"] for call in connection.execute.call_args_list],
            [True, False, False],
        )
