"""Simulate hotel bookings from validated SLTDA monthly arrival counts."""

import argparse
import csv
import hashlib
import io
import json
import logging
import math
import os
import re
from calendar import monthrange
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import numpy as np
import pandas as pd

if __package__:
    from .extract_tourism import partition_lock, retry_permission
    from .tourism_paths import LEGACY_TOURISM_DIR, PROJECT_ROOT, resolve_tourism_output_dir
else:
    from extract_tourism import partition_lock, retry_permission
    from tourism_paths import LEGACY_TOURISM_DIR, PROJECT_ROOT, resolve_tourism_output_dir

LOCATIONS_FILE = PROJECT_ROOT / "config" / "locations.json"
CONFIG_FILE = PROJECT_ROOT / "config" / "booking_simulation.json"
OUTPUT_DIR = PROJECT_ROOT / "data" / "raw" / "bookings"
LOGGER = logging.getLogger(__name__)
MONTHS = range(1, 13)
HOTELS_PER_DESTINATION = 5
UNSPECIFIED = "Unspecified"
BOOKING_FIELDS = (
    "booking_id",
    "booking_date",
    "check_in_date",
    "check_out_date",
    "destination",
    "hotel_id",
    "country",
    "room_type",
    "booking_channel",
    "guests",
    "rooms",
    "nights",
    "nightly_rate_usd",
    "total_amount_usd",
    "booking_status",
    "payment_status",
    "is_synthetic",
)
LEAD_DAYS = (0, 180)
STAY_NIGHTS = (1, 14)
ROOM_COUNTS = (1, 3)
MAX_GUESTS_PER_ROOM = 3


def file_reference(path: Path, content: bytes) -> dict[str, str]:
    """Record the path and exact input content used in the simulation."""
    path = path.relative_to(PROJECT_ROOT) if path.is_relative_to(PROJECT_ROOT) else path
    return {"path": path.as_posix(), "sha256": hashlib.sha256(content).hexdigest()}


def read_rows(content: bytes, required: set[str]) -> list[dict[str, str]]:
    """Read a UTF-8 CSV and reject an incomplete header or malformed rows."""
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    header = reader.fieldnames or []
    if not required <= set(header) or len(header) != len(set(header)):
        raise ValueError(f"invalid CSV header, required columns: {sorted(required)}")
    rows = list(reader)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError("CSV contains a row with the wrong number of columns")
    return rows


def count(value: str) -> int:
    """Read a non-negative integer count from a processed CSV."""
    if not value.isascii() or not value.isdecimal():
        raise ValueError(f"invalid count: {value!r}")
    return int(value)


@dataclass(frozen=True)
class MonthDemand:
    """Validated monthly arrival counts and the source files they came from."""

    month: int
    arrivals_by_country: dict[str, int]
    status: str
    sources: dict[str, dict[str, str]]

    @property
    def total(self) -> int:
        return sum(self.arrivals_by_country.values())


def check_quality(report: dict[str, Any], year: int, month: int, approvals: set[str]) -> str:
    """Require a validated partition and explicit approval for source warnings."""
    period = (report.get("year"), report.get("month"))
    if any(type(value) is not int for value in period) or period != (year, month):
        raise ValueError("quality report period does not match the partition")
    status = report.get("status")
    if status not in ("PASS", "WARNING"):
        raise ValueError(f"quality status {status!r} is not usable")
    checks = report.get("checks")
    issues = report.get("issues")
    required = {
        "duplicate_detail",
        "detail_air_plus_sea",
        "national_detail_monthly",
        "national_monthly_summary",
    }
    if not isinstance(checks, dict) or not required <= checks.keys() or not isinstance(issues, list):
        raise ValueError("quality report is missing validation checks or issues")
    for result in checks.values():
        if (
            not isinstance(result, dict)
            or set(result) != {"PASS", "WARNING", "ERROR"}
            or any(type(value) is not int or value < 0 for value in result.values())
        ):
            raise ValueError("invalid quality check counts")
        if result["ERROR"]:
            raise ValueError("quality checks contain critical errors")
    if any(not isinstance(issue, dict) or issue.get("severity") != "WARNING" for issue in issues):
        raise ValueError("quality issues contain critical errors or an invalid severity")
    warnings = sum(result["WARNING"] for result in checks.values())
    if warnings != len(issues) or (status == "WARNING") != bool(warnings):
        raise ValueError("quality status does not agree with the reported warnings")
    if status == "WARNING" and f"{year:04d}-{month:02d}" not in approvals:
        raise ValueError("WARNING partition has not been approved in the simulation configuration")
    return status


def read_month(directory: Path, year: int, month: int, approvals: set[str]) -> MonthDemand:
    """Validate the partition and aggregate only monthly total_arrivals for demand."""
    marker = directory / "data_quality_report.json"
    original_marker = marker.read_bytes()
    report = json.loads(original_marker)
    if not isinstance(report, dict):
        raise ValueError("quality report must contain a JSON object")
    status = check_quality(report, year, month, approvals)

    details = directory / "country_arrivals.csv"
    summary = directory / "monthly_summary.csv"
    detail_bytes, summary_bytes = details.read_bytes(), summary.read_bytes()
    if marker.read_bytes() != original_marker:
        raise ValueError("partition changed while it was being read")
    rows = read_rows(
        detail_bytes,
        {
            "year",
            "month",
            "region",
            "subregion",
            "country",
            "is_other",
            "arrivals_by_air",
            "arrivals_by_sea",
            "total_arrivals",
        },
    )
    summaries = read_rows(summary_bytes, {"year", "month", "total_arrivals", "summary_total_arrivals"})
    reported_count = report.get("detailed_record_count")
    if not rows or type(reported_count) is not int or reported_count != len(rows) or len(summaries) != 1:
        raise ValueError("CSV record counts do not match a complete monthly partition")

    arrivals: Counter[str] = Counter()
    seen: set[tuple[str, ...]] = set()
    for row in rows:
        if (count(row["year"]), count(row["month"])) != (year, month):
            raise ValueError("country row period does not match the partition")
        country = row["country"].strip()
        is_other = row["is_other"].casefold()
        if (
            not country
            or is_other not in ("true", "false")
            or (country.casefold() == "others") != (is_other == "true")
            or country.casefold() == UNSPECIFIED.casefold()
        ):
            raise ValueError("invalid country or Others classification")
        if is_other == "true":
            region, subregion = (row[key].strip().casefold() for key in ("region", "subregion"))
            if not region:
                raise ValueError("Others row has no geographical bucket")
            key = ("others", region, subregion)
        else:
            key = (country.casefold(),)
        if key in seen:
            raise ValueError(f"duplicate country row: {key}")
        seen.add(key)
        total = count(row["total_arrivals"])
        if total != count(row["arrivals_by_air"]) + count(row["arrivals_by_sea"]):
            raise ValueError("country detail does not reconcile to air plus sea")
        arrivals[UNSPECIFIED if is_other == "true" else country] += total

    national = summaries[0]
    reported = report.get("monthly_summary")
    total = sum(arrivals.values())
    if (
        (count(national["year"]), count(national["month"])) != (year, month)
        or not isinstance(reported, dict)
        or (reported.get("year"), reported.get("month")) != (year, month)
    ):
        raise ValueError("national summary is missing or assigned to the wrong period")
    for field in ("total_arrivals", "summary_total_arrivals"):
        if (
            count(national[field]) != total
            or type(reported.get(field)) is not int
            or reported[field] != total
        ):
            raise ValueError("country arrivals do not reconcile to the published monthly totals")
    return MonthDemand(
        month,
        dict(sorted(arrivals.items())),
        status,
        {
            "country_arrivals": file_reference(details, detail_bytes),
            "monthly_summary": file_reference(summary, summary_bytes),
            "data_quality_report": file_reference(marker, original_marker),
        },
    )


def read_tourism(root: Path, year: int, approvals: set[str]) -> list[MonthDemand]:
    """Require all twelve usable monthly partitions before generating any bookings."""
    demand = []
    for month in MONTHS:
        directory = root / f"year={year:04d}" / f"month={month:02d}"
        try:
            demand.append(read_month(directory, year, month, approvals))
        except (OSError, ValueError, csv.Error) as exc:
            raise ValueError(f"invalid tourism partition {directory}: {exc}") from exc
    return demand


def positive(value: object, description: str) -> float:
    """Validate a finite positive weight or price from the configuration."""
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{description} must be a finite positive number")
    return float(value)


def priced_options(options: dict[str, Any], price_field: str) -> tuple[dict[str, float], dict[str, float]]:
    """Read configured sampling weights and the corresponding pricing values."""
    if not isinstance(options, dict) or not options:
        raise ValueError(f"missing options for {price_field}")
    weights, prices = {}, {}
    for name, option in sorted(options.items()):
        if not name.strip() or not isinstance(option, dict):
            raise ValueError(f"invalid option for {price_field}: {name!r}")
        weights[name] = positive(option.get("weight"), f"{name} weight")
        prices[name] = positive(option.get(price_field), f"{name} {price_field}")
    return weights, prices


@dataclass(frozen=True)
class Simulation:
    """The approved assumptions and the normalized options needed for sampling."""

    assumptions: dict[str, Any]
    sources: dict[str, dict[str, str]]
    destination_weights: dict[str, float]
    price_factors: dict[str, float]
    room_weights: dict[str, float]
    room_rates: dict[str, float]
    channels: dict[str, float]
    price_range: tuple[float, float]
    cancellation: float
    no_show: float


def load_simulation(config: Path, locations: Path) -> Simulation:
    """Verify that simulation assumptions cover the five configured destinations."""
    config_bytes, location_bytes = config.read_bytes(), locations.read_bytes()
    settings, destinations = json.loads(config_bytes), json.loads(location_bytes)
    if not isinstance(settings, dict) or not isinstance(destinations, list) or len(destinations) != 5:
        raise ValueError("simulation requires a configuration object and five destinations")
    names = [item.get("name") if isinstance(item, dict) else None for item in destinations]
    if any(not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) for name in names):
        raise ValueError("locations must have valid destination names")
    weights, factors = priced_options(settings.get("destinations"), "price_multiplier")
    if len(set(names)) != 5 or set(names) != weights.keys():
        raise ValueError("simulation destinations must match the five unique locations")
    room_weights, room_rates = priced_options(settings.get("room_types"), "base_rate_usd")
    channels = settings.get("booking_channels")
    if not isinstance(channels, dict) or not channels or any(not name.strip() for name in channels):
        raise ValueError("booking_channels must contain named channels")
    channel_weights = {key: positive(value, f"{key} weight") for key, value in sorted(channels.items())}
    pricing = settings.get("pricing")
    if not isinstance(pricing, dict):
        raise ValueError("missing pricing configuration")
    low = positive(pricing.get("minimum_rate_multiplier"), "minimum rate multiplier")
    high = positive(pricing.get("maximum_rate_multiplier"), "maximum rate multiplier")
    if low > high or not math.isfinite(max(room_rates.values()) * max(factors.values()) * high * 100):
        raise ValueError("invalid nightly price range")

    probabilities = settings.get("status_probabilities")
    if not isinstance(probabilities, dict):
        raise ValueError("missing status probabilities")
    cancellation, no_show = probabilities.get("cancellation"), probabilities.get("no_show")
    if any(type(value) not in (int, float) or not 0 <= value <= 1 for value in (cancellation, no_show)):
        raise ValueError("cancellation and no-show probabilities must be between zero and one")
    approvals = settings.get("approved_warning_months")
    if not isinstance(approvals, list) or any(
        not isinstance(period, str) or not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", period)
        for period in approvals
    ):
        raise ValueError("approved_warning_months must be a list of YYYY-MM periods")
    return Simulation(
        settings,
        {
            "simulation_config": file_reference(config, config_bytes),
            "locations": file_reference(locations, location_bytes),
        },
        weights,
        factors,
        room_weights,
        room_rates,
        channel_weights,
        (low, high),
        float(cancellation),
        float(no_show),
    )


def allocate_months(demand: Sequence[MonthDemand], records: int) -> list[int]:
    """Allocate an exact record count in proportion to arrivals using largest remainders."""
    total = sum(item.total for item in demand)
    if not total:
        raise ValueError("the selected year has no arrivals to sample")
    shares = [divmod(records * item.total, total) for item in demand]
    allocated = [whole for whole, _ in shares]
    remaining = records - sum(allocated)
    order = sorted(range(len(shares)), key=lambda i: (-shares[i][1], demand[i].month))
    for index in order[:remaining]:
        allocated[index] += 1
    return allocated


def sample_labels(
    rng: np.random.Generator, weights: dict[str, float] | dict[str, int], size: int
) -> list[str]:
    """Draw labels from normalized weights in a stable order."""
    labels = sorted(weights)
    values = np.array([weights[label] for label in labels], dtype=float)
    values /= values.max()
    return rng.choice(labels, size=size, p=values / values.sum()).tolist()


def booking_status(
    booked: date, check_in: date, check_out: date, reference: date, cancelled: bool, no_show: bool
) -> tuple[str, str]:
    """Assign booking and payment states as of the simulation reference date."""
    if booked > reference:
        return "scheduled", "not_due"
    if cancelled:
        return "cancelled", "not_charged"
    if check_in > reference:
        return "confirmed", "pending"
    if no_show:
        return "no_show", "not_charged"
    if check_out <= reference:
        return "completed", "paid"
    return "checked_in", "paid"


def dollars(cents: int) -> str:
    """Serialize a positive amount with exact cent precision."""
    whole, fraction = divmod(cents, 100)
    return f"{whole}.{fraction:02d}"


def generate_bookings(
    demand: Sequence[MonthDemand], config: Simulation, year: int, records: int, seed: int, reference: date
) -> tuple[dict[int, pd.DataFrame], list[dict[str, str]]]:
    """Build synthetic bookings and a stable five-hotel catalog for each destination."""
    hotels = {
        destination: [f"H-{destination}-{i:02d}" for i in range(1, HOTELS_PER_DESTINATION + 1)]
        for destination in sorted(config.destination_weights)
    }
    rng = np.random.default_rng(seed)
    frames = {}
    sequence = 0
    for item, size in zip(demand, allocate_months(demand, records), strict=True):
        rows = []
        if size:
            countries = sample_labels(rng, item.arrivals_by_country, size)
            destinations = sample_labels(rng, config.destination_weights, size)
            room_types = sample_labels(rng, config.room_weights, size)
            channels = sample_labels(rng, config.channels, size)
            days = rng.integers(1, monthrange(year, item.month)[1] + 1, size=size)
            leads = rng.integers(LEAD_DAYS[0], LEAD_DAYS[1] + 1, size=size)
            nights = rng.integers(STAY_NIGHTS[0], STAY_NIGHTS[1] + 1, size=size)
            rooms = rng.integers(ROOM_COUNTS[0], ROOM_COUNTS[1] + 1, size=size)
            guests = rng.integers(rooms, rooms * MAX_GUESTS_PER_ROOM + 1)
            hotel_indexes = rng.integers(0, HOTELS_PER_DESTINATION, size=size)
            rate_factors = rng.uniform(*config.price_range, size=size)
            cancellations, no_shows = rng.random((2, size))
            for i, (destination, room_type) in enumerate(zip(destinations, room_types, strict=True)):
                sequence += 1
                check_in = date(year, item.month, int(days[i]))
                booked = check_in - timedelta(days=int(leads[i]))
                stay, room_count = int(nights[i]), int(rooms[i])
                check_out = check_in + timedelta(days=stay)
                rate = max(
                    1,
                    round(
                        config.room_rates[room_type]
                        * config.price_factors[destination]
                        * rate_factors[i]
                        * 100
                    ),
                )
                status, payment = booking_status(
                    booked,
                    check_in,
                    check_out,
                    reference,
                    cancellations[i] < config.cancellation,
                    no_shows[i] < config.no_show,
                )
                rows.append(
                    (
                        f"B-{year:04d}-{sequence:06d}",
                        booked.isoformat(),
                        check_in.isoformat(),
                        check_out.isoformat(),
                        destination,
                        hotels[destination][hotel_indexes[i]],
                        countries[i],
                        room_type,
                        channels[i],
                        int(guests[i]),
                        room_count,
                        stay,
                        dollars(rate),
                        dollars(rate * room_count * stay),
                        status,
                        payment,
                        True,
                    )
                )
        frames[item.month] = pd.DataFrame.from_records(rows, columns=BOOKING_FIELDS)
    catalog = [
        {"hotel_id": hotel, "destination": destination}
        for destination, identifiers in hotels.items()
        for hotel in identifiers
    ]
    return frames, catalog


def publish(output: Path, year: int, frames: dict[int, pd.DataFrame], metadata: dict[str, Any]) -> None:
    """Stage all files, close their handles, and replace the year metadata last."""
    year_dir = output / f"year={year:04d}"
    marker = year_dir / "dataset_metadata.json"
    staged: dict[Path, Path] = {}
    with partition_lock(output / f".{year_dir.name}.lock"):
        try:
            # Also write header-only months so a smaller rerun clears old monthly rows.
            files: list[tuple[Path, pd.DataFrame | None]] = [
                (year_dir / f"month={month:02d}" / "bookings.csv", frames[month]) for month in MONTHS
            ]
            files.append((marker, None))
            for target, frame in files:
                retry_permission(lambda: target.parent.mkdir(parents=True, exist_ok=True))
                with NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    newline="",
                    dir=target.parent,
                    prefix=".bookings-stage-",
                    suffix=".tmp",
                    delete=False,
                ) as stream:
                    staged[target] = Path(stream.name)
                    if frame is None:
                        json.dump(metadata, stream, indent=2, ensure_ascii=False, allow_nan=False)
                        stream.write("\n")
                    else:
                        frame.to_csv(stream, index=False, lineterminator="\n")
            retry_permission(lambda: marker.unlink(missing_ok=True))
            for target, temporary in staged.items():
                retry_permission(lambda: os.replace(temporary, target))
        finally:
            for temporary in staged.values():
                try:
                    retry_permission(lambda: temporary.unlink(missing_ok=True))
                except OSError as exc:
                    log_event(
                        logging.WARNING, "bookings_stage_cleanup_failed", path=str(temporary), error=str(exc)
                    )


def log_event(level: int, event: str, **fields: object) -> None:
    """Emit machine-readable booking generation events."""
    LOGGER.log(level, "%s", json.dumps(dict(event=event, level=logging.getLevelName(level), **fields)))


def main(argv: Sequence[str] | None = None) -> int:
    """Resolve configuration, generate one year, and publish its monthly CSVs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=2025)
    parser.add_argument("--records", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--tourism-dir", type=Path, help="root containing validated tourism partitions")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR, help="booking output root")
    parser.add_argument("--config", type=Path, default=CONFIG_FILE, help="simulation assumptions JSON")
    parser.add_argument(
        "--reference-date", type=date.fromisoformat, help="as-of date for statuses (YYYY-MM-DD)"
    )
    args = parser.parse_args(argv)
    if not 1000 <= args.year <= 9998 or args.records < 1 or args.seed < 0:
        parser.error("use a year between 1000 and 9998, a positive record count and a non-negative seed")

    tourism = Path(os.path.abspath(resolve_tourism_output_dir(args.tourism_dir)))
    output = Path(os.path.abspath(args.output_dir))
    config_path = Path(os.path.abspath(args.config))
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        if any(path.is_relative_to(LEGACY_TOURISM_DIR) for path in (tourism, output, config_path)):
            raise ValueError(
                "the legacy tourism directory is unavailable; use tourism_v2 or another location"
            )
        if output.is_relative_to(tourism) or tourism.is_relative_to(output):
            raise ValueError("booking output and tourism source must use separate directory trees")
        config = load_simulation(config_path, LOCATIONS_FILE)
        reference = args.reference_date or date.fromisoformat(
            f"{args.year:04d}-{config.assumptions.get('reference_month_day')}"
        )
        demand = read_tourism(tourism, args.year, set(config.assumptions["approved_warning_months"]))
        frames, hotels = generate_bookings(demand, config, args.year, args.records, args.seed, reference)
        metadata = dict(
            year=args.year,
            seed=args.seed,
            record_count=args.records,
            is_synthetic=True,
            reference_date=reference.isoformat(),
            simulation_config=config.assumptions,
            hotels=hotels,
            sources=dict(tourism_root=tourism.as_posix(), **config.sources),
            monthly=[
                dict(
                    month=item.month,
                    arrivals=item.total,
                    bookings=len(frames[item.month]),
                    unspecified_arrivals=item.arrivals_by_country.get(UNSPECIFIED, 0),
                    quality_status=item.status,
                    source_files=item.sources,
                )
                for item in demand
            ],
            simulation_assumptions=dict(
                tourist_arrivals="Monthly SLTDA arrivals supply the weights for simulated hotel demand.",
                demand="Largest-remainder monthly allocation and country sampling use monthly total_arrivals.",
                unspecified_country="Unspecified pools the arrivals in all source Others buckets in each month.",
                check_in="Uniform date within each month",
                hotel_selection="Uniform within each destination",
                lead_days=LEAD_DAYS,
                stay_nights=STAY_NIGHTS,
                rooms=ROOM_COUNTS,
                guests_per_room_max=MAX_GUESTS_PER_ROOM,
                nightly_price="Room base rate times destination and uniformly sampled pricing multipliers.",
                realized_revenue="Count only completed and paid bookings. Total amount is the booking value.",
                status_pairs={
                    "scheduled": "not_due",
                    "confirmed": "pending",
                    "checked_in": "paid",
                    "completed": "paid",
                    "cancelled": "not_charged",
                    "no_show": "not_charged",
                },
                rng="NumPy default_rng (PCG64)",
                numpy_version=np.__version__,
                pandas_version=pd.__version__,
            ),
        )
        publish(output, args.year, frames, metadata)
    except (OSError, ValueError, OverflowError) as exc:
        log_event(logging.ERROR, "bookings_generation_failed", year=args.year, error=str(exc))
        return 1
    log_event(
        logging.INFO,
        "bookings_generation_complete",
        year=args.year,
        records=args.records,
        hotels=len(hotels),
        seed=args.seed,
        output=str(output / f"year={args.year:04d}"),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
