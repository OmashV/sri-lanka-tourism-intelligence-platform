"""Discover and normalize partitioned Open-Meteo daily observations."""

import re
from calendar import monthrange
from functools import partial
from pathlib import Path

from src.ingestion.extract_weather import LOCATIONS_FILE, MEASUREMENTS, OUTPUT_DIR, load_locations

from .common import InvalidSource, Job, RowBatch, Snapshot, SourceFile, iso_date, numeric, required_text


def read_weather(path: Path, location: str, year: int) -> Snapshot:
    """Validate dates and arrays, preserving units and missing measurements."""
    match = re.fullmatch(r"month=(0[1-9]|1[0-2])", path.parent.name)
    if not match:
        raise InvalidSource("Invalid weather month partition.")
    month = int(match[1])
    source = SourceFile.read(path)
    data = source.json_object()
    daily, units = data.get("daily"), data.get("daily_units")
    if not isinstance(daily, dict) or not isinstance(units, dict):
        raise InvalidSource("Weather requires daily and daily_units objects.")
    raw_dates = daily.get("time")
    if not isinstance(raw_dates, list) or not raw_dates or len(raw_dates) > monthrange(year, month)[1]:
        raise InvalidSource("Weather must contain daily dates within its month.")
    dates = [iso_date(value, "daily.time") for value in raw_dates]
    first, last = dates[0], dates[-1]
    if (
        (first.year, first.month) != (year, month)
        or (last.year, last.month) != (year, month)
        or any((day - first).days != index for index, day in enumerate(dates))
    ):
        raise InvalidSource("Weather dates must be consecutive and within the partition month.")
    arrays = [daily.get(name) for name in MEASUREMENTS]
    if any(not isinstance(values, list) or len(values) != len(dates) for values in arrays):
        raise InvalidSource("Weather measurement arrays must align with daily.time.")
    if any(isinstance(value, str) for array in arrays for value in array):
        raise InvalidSource("Weather measurements must be JSON numbers or nulls.")
    lineage = {
        "source_file": source.name,
        "location_id": location,
        "source_timezone": required_text(data.get("timezone"), "weather timezone"),
        "time_unit": required_text(units.get("time"), "time unit"),
    }
    lineage.update({f"{name}_unit": required_text(units.get(name), f"{name} unit") for name in MEASUREMENTS})
    rows = []
    for index, day in enumerate(dates):
        values = {
            name: None if array[index] is None else numeric(array[index], name)
            for name, array in zip(MEASUREMENTS, arrays, strict=True)
        }
        if values["precipitation_sum"] is not None and values["precipitation_sum"] < 0:
            raise InvalidSource("Weather precipitation cannot be negative.")
        rows.append(dict(lineage, weather_date=day, **values))
    return Snapshot(
        (source,),
        (
            RowBatch(
                "weather_daily", rows, {"location_id": location}, ("weather_date", first, last), upsert=True
            ),
        ),
    )


def weather_jobs(year: int, root: Path = OUTPUT_DIR, locations_path: Path = LOCATIONS_FILE) -> list[Job]:
    """Discover weather partitions for the configured destinations and selected year."""
    locations = load_locations(locations_path)
    jobs = []
    for location in sorted(locations, key=lambda item: item.name):
        parent = root / f"location={location.name}" / f"year={year:04d}"
        for directory in sorted(parent.glob("month=*")):
            key = directory.relative_to(root).as_posix()
            jobs.append(
                Job("weather", key, partial(read_weather, directory / "weather.json", location.name, year))
            )
    if not jobs:
        raise InvalidSource("No partitioned weather sources found for the reporting year.")
    return jobs
