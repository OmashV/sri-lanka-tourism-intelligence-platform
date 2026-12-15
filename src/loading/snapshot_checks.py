"""Read-only preflight and warehouse checks for a tourism snapshot."""

import argparse
import calendar
import logging
from datetime import date
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from src.database.connection import get_engine
from src.ingestion.extract_weather import LOCATIONS_FILE, load_locations
from src.ingestion.tourism_paths import PROJECT_ROOT

from .common import InvalidSource
from .load_data import DISCOVERY
from .load_tourism import require_tourism_path

LOGGER = logging.getLogger(__name__)
VERIFICATION_SQL = PROJECT_ROOT / "sql/verification/airflow_snapshot.sql"
MONTHS = range(1, 13)
WEATHER_UNITS = {
    "temperature_2m_max_unit": {"°c", "°f"},
    "temperature_2m_min_unit": {"°c", "°f"},
    "precipitation_sum_unit": {"mm", "cm", "inch"},
}


def validate_snapshot(dataset: str, year: int, locations: set[str], source_dir: Path | None = None) -> None:
    if source_dir is None:
        jobs = DISCOVERY[dataset](year)
    else:
        require_tourism_path(source_dir)
        jobs = DISCOVERY[dataset](year, root=source_dir.absolute())
    if dataset == "weather":
        expected = {
            f"location={location}/year={year:04d}/month={month:02d}": calendar.monthrange(year, month)[1]
            for location in locations
            for month in MONTHS
        }
        actual = {job.key for job in jobs}
        if actual != expected.keys():
            raise InvalidSource(
                f"Weather coverage mismatch. Missing: {sorted(expected.keys() - actual)}. "
                f"Unexpected: {sorted(actual - expected.keys())}."
            )

    records = 0
    warnings = 0
    for job in jobs:
        try:
            snapshot = job.prepare()
            if dataset == "weather":
                if snapshot.records != expected[job.key]:
                    raise InvalidSource("Expected daily observations for the entire month.")
                for row in snapshot.batches[0].rows:
                    if any(row[field].strip().lower() not in units for field, units in WEATHER_UNITS.items()):
                        raise InvalidSource("Unsupported weather measurement unit for the Silver model.")
            elif dataset == "tourism":
                report = snapshot.document.source.json_object()
                if snapshot.document.fields["validation_status"] == "WARNING":
                    count = len(report["issues"])
                    warnings += count
                    LOGGER.warning("Reviewed tourism warnings preserved for %s (issues=%s)", job.key, count)
            else:
                report = snapshot.document.source.json_object()
                if {int(month["month"]) for month in report["monthly"]} != set(
                    MONTHS
                ) or snapshot.records == 0:
                    raise InvalidSource(
                        "Expected booking files for all 12 months and a positive annual record count."
                    )
                if any(hotel["destination"] not in locations for hotel in report["hotels"]):
                    raise InvalidSource(
                        "A booking hotel uses a destination outside the location configuration."
                    )
            records += snapshot.records
        except ValueError as error:
            raise InvalidSource(f"{job.key}: {error}") from error
    LOGGER.info(
        "Snapshot validated dataset=%s year=%s partitions=%s rows=%s warnings=%s",
        dataset,
        year,
        len(jobs),
        records,
        warnings,
    )


def verify_warehouse(year: int, locations: set[str], *, frozen_reference: bool = True) -> None:
    """Check year-specific reconciliation and, for replay, the frozen 2025 reference."""
    query = text(VERIFICATION_SQL.read_text(encoding="utf-8"))
    engine = get_engine()
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            checks = (
                connection.execute(
                    query,
                    {
                        "year": year,
                        "first_day": date(year, 1, 1),
                        "last_day": date(year, 12, 31),
                        "location_ids": sorted(locations),
                        "location_count": len(locations),
                        "weather_count": len(locations) * (365 + calendar.isleap(year)),
                        "check_reference": frozen_reference and year == 2025,
                    },
                )
                .mappings()
                .all()
            )
    finally:
        engine.dispose()

    failures = []
    for check in checks:
        LOGGER.info(
            "Warehouse check year=%s metric=%s staged=%s gold=%s expected=%s passed=%s",
            year,
            check["metric"],
            check["staged"],
            check["gold"],
            check["expected"],
            check["passed"],
        )
        if not check["passed"]:
            failures.append(check["metric"])
    if not checks or failures:
        raise InvalidSource(
            f"Warehouse reconciliation failed for {year}. Failed checks: {', '.join(failures) or 'no results'}."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("weather", "tourism", "bookings", "verify"))
    parser.add_argument("year", type=int)
    parser.add_argument("--source-dir", type=Path, help="override the partition root for a dataset check")
    parser.add_argument(
        "--dynamic-only", action="store_true", help="verify without the frozen 2025 replay totals"
    )
    args = parser.parse_args()
    if not 1000 <= args.year <= 9998:
        parser.error("use a reporting year between 1000 and 9998")
    if (args.check == "verify" and args.source_dir is not None) or (
        args.check != "verify" and args.dynamic_only
    ):
        parser.error("use --source-dir for dataset checks or --dynamic-only for warehouse verification")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        locations = {location.name for location in load_locations(LOCATIONS_FILE)}
        if args.check == "verify":
            verify_warehouse(args.year, locations, frozen_reference=not args.dynamic_only)
        else:
            validate_snapshot(args.check, args.year, locations, args.source_dir)
    except OperationalError:
        LOGGER.error(
            "Warehouse connection or transaction failed. Check that PostgreSQL is healthy and credentials are current."
        )
        return 1
    except SQLAlchemyError:
        LOGGER.error(
            "Warehouse verification query failed. Check staging and Gold schemas and read permissions."
        )
        return 2
    except (OSError, ValueError) as error:
        LOGGER.error("Check %s failed for year %s. %s", args.check, args.year, error)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
