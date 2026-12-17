"""Check read-only orchestration gates using fixtures and a mocked warehouse."""

import calendar
import unittest
from unittest.mock import MagicMock, patch

from src.loading import snapshot_checks as checks
from src.loading.common import InvalidSource, Job, RowBatch, Snapshot


class TestSnapshotChecks(unittest.TestCase):
    def setUp(self):
        self.year = 2024
        self.locations = {"ella"}
        self.reading = dict(
            temperature_2m_max=None,
            temperature_2m_max_unit="°C",
            temperature_2m_min_unit="°C",
            precipitation_sum_unit="mm",
        )

    def weather_jobs(self):
        jobs = []
        for month in range(1, 13):
            days = calendar.monthrange(self.year, month)[1]
            snapshot = Snapshot((), (RowBatch("weather_daily", [self.reading] * days),))
            jobs.append(
                Job(
                    "weather",
                    f"location=ella/year={self.year}/month={month:02d}",
                    lambda value=snapshot: value,
                )
            )
        return jobs

    def test_weather_requires_every_configured_location_month(self):
        with patch.dict(checks.DISCOVERY, weather=lambda year: self.weather_jobs()[:-1]):
            with self.assertRaisesRegex(InvalidSource, "month=12"):
                checks.validate_snapshot("weather", self.year, self.locations)

    def test_weather_full_leap_year_allows_null_readings(self):
        with patch.dict(checks.DISCOVERY, weather=lambda year: self.weather_jobs()):
            with self.assertLogs(checks.LOGGER, level="INFO") as logs:
                checks.validate_snapshot("weather", self.year, self.locations)
            self.assertIn("rows=366", logs.output[-1])

    def test_weather_rejects_partial_month(self):
        jobs = self.weather_jobs()
        incomplete = Snapshot((), (RowBatch("weather_daily", [self.reading] * 28),))
        jobs[1] = Job("weather", jobs[1].key, lambda: incomplete)
        with patch.dict(checks.DISCOVERY, weather=lambda year: jobs):
            with self.assertRaisesRegex(InvalidSource, "entire month"):
                checks.validate_snapshot("weather", self.year, self.locations)

    def test_weather_rejects_unknown_measurement_unit(self):
        self.reading["temperature_2m_max_unit"] = "K"
        with patch.dict(checks.DISCOVERY, weather=lambda year: self.weather_jobs()):
            with self.assertRaisesRegex(InvalidSource, "Unsupported weather measurement unit"):
                checks.validate_snapshot("weather", self.year, self.locations)

    def test_warehouse_uses_bound_year_and_read_only_transaction_and_fails_on_mismatch(self):
        engine = MagicMock()
        connection = engine.begin.return_value.__enter__.return_value
        connection.execute.return_value.mappings.return_value.all.return_value = [
            {"metric": "weather rows", "staged": 366, "gold": 365, "expected": 366, "passed": False},
        ]
        with patch.object(checks, "get_engine", return_value=engine):
            with self.assertRaisesRegex(InvalidSource, "Failed checks: weather rows"):
                checks.verify_warehouse(self.year, self.locations)
        connection.exec_driver_sql.assert_called_once_with(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
        )
        params = connection.execute.call_args.args[1]
        self.assertEqual(
            (params["year"], params["weather_count"], params["location_ids"]), (2024, 366, ["ella"])
        )
        engine.dispose.assert_called_once()


if __name__ == "__main__":
    unittest.main()
