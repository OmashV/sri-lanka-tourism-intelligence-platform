"""Fetch and archive daily Open-Meteo weather for configured destinations."""

import argparse
import json
import logging
import math
import re
from calendar import monthrange
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API_URL = "https://archive-api.open-meteo.com/v1/archive"
TIMEZONE = "Asia/Colombo"
MEASUREMENTS = ("temperature_2m_max", "temperature_2m_min", "precipitation_sum")
REQUEST_TIMEOUT = 30

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOCATIONS_FILE = PROJECT_ROOT / "config" / "locations.json"
OUTPUT_DIR = PROJECT_ROOT / "data" / "raw" / "weather"
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Location:
    """A destination and its Open-Meteo request coordinates."""

    name: str
    latitude: float
    longitude: float


def load_locations(path: Path) -> list[Location]:
    """Read the destination config and validate names and coordinate ranges."""
    with path.open(encoding="utf-8") as file:
        config = json.load(file)

    if not isinstance(config, list) or not config:
        raise ValueError("locations config must be a non-empty JSON array")

    locations = []
    seen_names = set()
    for index, item in enumerate(config, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"location {index} must be a JSON object")

        name = item.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
            raise ValueError(f"location {index} has an invalid partition name")
        if name in seen_names:
            raise ValueError(f"duplicate location name: {name}")

        latitude = item.get("latitude")
        longitude = item.get("longitude")
        if type(latitude) not in (int, float) or not -90 <= latitude <= 90:
            raise ValueError(f"{name}: latitude must be a number between -90 and 90")
        if type(longitude) not in (int, float) or not -180 <= longitude <= 180:
            raise ValueError(f"{name}: longitude must be a number between -180 and 180")

        seen_names.add(name)
        locations.append(Location(name, float(latitude), float(longitude)))

    return locations


def parse_date(value: str) -> date:
    """Parse a CLI date in YYYY-MM-DD format."""
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "expected a valid date in YYYY-MM-DD format"
        ) from None
    if value != parsed.isoformat():
        raise argparse.ArgumentTypeError("expected a date in YYYY-MM-DD format")
    return parsed


def monthly_ranges(start_date: date, end_date: date) -> Iterator[tuple[date, date]]:
    """Yield inclusive date ranges clipped to each intersecting calendar month."""
    current = start_date
    while current <= end_date:
        last_day = monthrange(current.year, current.month)[1]
        partition_end = min(current.replace(day=last_day), end_date)
        yield current, partition_end
        if partition_end == end_date:
            break
        current = partition_end + timedelta(days=1)


def create_session() -> requests.Session:
    """Create a reusable HTTPS session with bounded status retries for GETs."""
    retries = Retry(
        total=3,
        connect=0,
        read=0,
        other=0,
        allowed_methods=frozenset({"GET"}),
        status_forcelist=(429, 500, 502, 503, 504),
        backoff_factor=1,
        respect_retry_after_header=False,
        raise_on_status=False,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retries))
    return session


def log_event(level: int, event: str, **fields: object) -> None:
    """Emit a structured ingestion event as a single JSON log line."""
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": logging.getLevelName(level),
        "event": event,
        **fields,
    }
    LOGGER.log(level, "%s", json.dumps(record))


def validate_weather(
    data: object, start_date: date, end_date: date
) -> dict[str, list[str]]:
    """Validate the daily arrays and return the dates of null measurements."""
    if not isinstance(data, dict) or not isinstance(data.get("daily"), dict):
        raise ValueError("response is missing the daily object")
    daily = data["daily"]
    dates = daily.get("time")
    if not isinstance(dates, list):
        raise ValueError("daily.time must be an array")

    expected_count = (end_date - start_date).days + 1
    if expected_count < 1:
        raise ValueError("start date must be on or before end date")
    if len(dates) != expected_count:
        raise ValueError(f"daily.time has {len(dates)} records, expected {expected_count}")
    expected_dates = [
        (start_date + timedelta(days=offset)).isoformat()
        for offset in range(expected_count)
    ]
    if dates != expected_dates:
        raise ValueError("daily.time must cover the requested range in order, one record per day")

    missing = {}
    for field in MEASUREMENTS:
        values = daily.get(field)
        if not isinstance(values, list):
            raise ValueError(f"daily.{field} must be an array")
        if len(values) != len(dates):
            raise ValueError(f"daily.{field} has {len(values)} values, expected {len(dates)}")

        missing_dates = []
        for day, value in zip(expected_dates, values):
            if value is None:
                missing_dates.append(day)
            elif type(value) not in (int, float) or (
                isinstance(value, float) and not math.isfinite(value)
            ):
                raise ValueError(f"daily.{field} has a non-numeric measurement on {day}")
        if missing_dates:
            missing[field] = missing_dates

    return missing


def extract_weather(
    session: requests.Session, location: Location, start_date: date, end_date: date
) -> bytes:
    """Fetch and validate one partition, returning the original JSON body."""
    response = session.get(
        API_URL,
        params={
            "latitude": location.latitude,
            "longitude": location.longitude,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "daily": ",".join(MEASUREMENTS),
            "timezone": TIMEZONE,
        },
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    missing = validate_weather(response.json(), start_date, end_date)
    for field, dates in missing.items():
        log_event(
            logging.WARNING,
            "missing_measurements",
            location=location.name,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            measurement=field,
            count=len(dates),
            dates=dates,
        )
    return response.content


def save_raw_data(content: bytes, destination: Path) -> None:
    """Write the original body to a sibling temp file and atomically replace the target."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as file:
            temp_path = Path(file.name)
            file.write(content)
        temp_path.replace(destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def run_ingestion(
    session: requests.Session,
    locations: Sequence[Location],
    start_date: date,
    end_date: date,
    output_dir: Path,
) -> int:
    """Process all destination/month partitions and return the number that failed."""
    failures = 0
    for location in locations:
        for first_day, last_day in monthly_ranges(start_date, end_date):
            destination = (
                output_dir
                / f"location={location.name}"
                / f"year={first_day.year:04d}"
                / f"month={first_day.month:02d}"
                / "weather.json"
            )
            partition = {
                "location": location.name,
                "start_date": first_day.isoformat(),
                "end_date": last_day.isoformat(),
                "path": str(destination),
            }
            try:
                content = extract_weather(session, location, first_day, last_day)
                save_raw_data(content, destination)
            except (requests.exceptions.RequestException, ValueError, OSError) as exc:
                failures += 1
                log_event(
                    logging.ERROR,
                    "partition_failed",
                    **partition,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
            else:
                log_event(
                    logging.INFO,
                    "partition_saved",
                    **partition,
                    records=(last_day - first_day).days + 1,
                )
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, run the extraction, and return its process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--start-date", type=parse_date, default="2025-01-01",
        help="first day, inclusive (default: %(default)s)",
    )
    parser.add_argument(
        "--end-date", type=parse_date, default="2025-12-31",
        help="last day, inclusive (default: %(default)s)",
    )
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR,
                        help="weather partition root (defaults to data/raw/weather)")
    args = parser.parse_args(argv)
    if args.start_date > args.end_date:
        parser.error("--start-date must be on or before --end-date")

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        locations = load_locations(LOCATIONS_FILE)
    except (OSError, ValueError) as exc:
        log_event(logging.ERROR, "config_failed", path=str(LOCATIONS_FILE), error=str(exc))
        return 1

    with create_session() as session:
        failures = run_ingestion(session, locations, args.start_date, args.end_date, args.output_dir)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
