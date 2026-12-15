"""Validate a complete synthetic booking snapshot before replacing a check-in year."""

from datetime import date
from decimal import localcontext
from functools import partial
from pathlib import Path
from typing import Any

from src.ingestion.generate_bookings import BOOKING_FIELDS, OUTPUT_DIR

from .common import (
    AuditDocument,
    InvalidSource,
    Job,
    RowBatch,
    Snapshot,
    SourceFile,
    boolean,
    csv_rows,
    integer,
    iso_date,
    numeric,
    required_text,
)

STATUS_PAIRS = {
    "scheduled": "not_due",
    "confirmed": "pending",
    "checked_in": "paid",
    "completed": "paid",
    "cancelled": "not_charged",
    "no_show": "not_charged",
}


def metadata_fields(metadata: dict[str, Any], year: int) -> tuple[int, dict[int, int], dict[str, str]]:
    """Verify the year, synthetic designation, declared files, and hotel catalog."""
    if (
        type(metadata.get("year")) is not int
        or metadata["year"] != year
        or metadata.get("is_synthetic") is not True
    ):
        raise InvalidSource("Booking metadata must identify this check-in year as synthetic.")
    records = integer(metadata.get("record_count"), "record_count")
    if type(metadata.get("seed")) is not int or metadata["seed"] < 0:
        raise InvalidSource("Booking seed must be a non-negative integer.")
    iso_date(metadata.get("reference_date"), "reference_date")
    for field in ("simulation_config", "simulation_assumptions"):
        if not isinstance(metadata.get(field), dict):
            raise InvalidSource(f"Booking metadata must contain {field}.")
    monthly = metadata.get("monthly")
    if not isinstance(monthly, list) or not monthly:
        raise InvalidSource("Booking metadata does not declare any monthly files.")
    months = {}
    for item in monthly:
        if not isinstance(item, dict):
            raise InvalidSource("Invalid booking month declaration.")
        month = integer(item.get("month"), "month", 1)
        if month > 12 or month in months:
            raise InvalidSource("Booking metadata declares an invalid or duplicate month.")
        months[month] = integer(item.get("bookings"), "bookings")
    if sum(months.values()) != records:
        raise InvalidSource("Booking metadata monthly counts do not sum to the annual count.")

    hotels: dict[str, str] = {}
    catalog = metadata.get("hotels")
    if not isinstance(catalog, list) or not catalog:
        raise InvalidSource("Booking metadata is missing the hotel catalog.")
    for hotel in catalog:
        if not isinstance(hotel, dict):
            raise InvalidSource("Invalid booking hotel catalog entry.")
        key = required_text(hotel.get("hotel_id"), "hotel_id")
        if key in hotels:
            raise InvalidSource("Booking metadata contains a duplicate hotel_id.")
        hotels[key] = required_text(hotel.get("destination"), "destination")
    return records, months, hotels


def booking_row(
    raw: dict[str, str], year: int, month: int, hotels: dict[str, str], source: SourceFile
) -> dict[str, Any]:
    """Convert the booking to database types and verify dates, amounts and identity."""
    dates = {name: iso_date(raw[name], name) for name in ("booking_date", "check_in_date", "check_out_date")}
    booked, check_in, check_out = dates.values()
    if (check_in.year, check_in.month) != (year, month) or not booked <= check_in < check_out:
        raise InvalidSource("Booking dates disagree with each other or the check-in partition.")
    counts = {name: integer(raw[name], name, 1) for name in ("guests", "rooms", "nights")}
    if counts["nights"] != (check_out - check_in).days:
        raise InvalidSource("Booking nights do not match the stay dates.")
    if not boolean(raw["is_synthetic"], "is_synthetic"):
        raise InvalidSource("Only synthetic booking rows may be loaded.")
    rate = numeric(raw["nightly_rate_usd"], "nightly_rate_usd")
    total = numeric(raw["total_amount_usd"], "total_amount_usd")
    with localcontext() as context:
        context.prec = max(context.prec, len(rate.as_tuple().digits) + 30)
        if rate <= 0 or total != rate * counts["nights"] * counts["rooms"]:
            raise InvalidSource("Booking amount does not match a positive nightly rate, rooms and nights.")
    labels = {
        name: required_text(raw[name], name)
        for name in (
            "booking_id",
            "destination",
            "hotel_id",
            "country",
            "room_type",
            "booking_channel",
            "booking_status",
            "payment_status",
        )
    }
    if hotels.get(labels["hotel_id"]) != labels["destination"]:
        raise InvalidSource("Booking hotel and destination disagree with the metadata catalog.")
    if STATUS_PAIRS.get(labels["booking_status"]) != labels["payment_status"]:
        raise InvalidSource("Booking and payment statuses disagree.")
    return dict(
        labels,
        **dates,
        **counts,
        nightly_rate_usd=rate,
        total_amount_usd=total,
        is_synthetic=True,
        source_file=source.name,
    )


def read_bookings(directory: Path, year: int) -> Snapshot:
    """Read every declared file and validate the annual snapshot as a whole."""
    marker = SourceFile.read(directory / "dataset_metadata.json")
    records, months, hotels = metadata_fields(marker.json_object(), year)
    expected = {directory / f"month={month:02d}" / "bookings.csv" for month in months}
    if set(directory.glob("month=*/bookings.csv")) != expected:
        raise InvalidSource("Booking files do not match the months declared in dataset metadata.")
    sources = {
        month: SourceFile.read(directory / f"month={month:02d}" / "bookings.csv") for month in sorted(months)
    }
    marker.verify_marker()
    rows = []
    identities = set()
    for month, source in sources.items():
        monthly = csv_rows(source, BOOKING_FIELDS)
        if len(monthly) != months[month]:
            raise InvalidSource(f"Booking count disagrees with metadata for month {month:02d}.")
        for raw in monthly:
            row = booking_row(raw, year, month, hotels, source)
            if row["booking_id"] in identities:
                raise InvalidSource("Booking snapshot contains a duplicate booking_id.")
            identities.add(row["booking_id"])
            rows.append(row)
    return Snapshot(
        (marker, *sources.values()),
        (RowBatch("bookings", rows, dates=("check_in_date", date(year, 1, 1), date(year, 12, 31))),),
        AuditDocument("booking_dataset_metadata", marker, {"year": year, "record_count": records}),
    )


def booking_jobs(year: int, root: Path = OUTPUT_DIR) -> list[Job]:
    """Book one transaction for the whole requested check-in year."""
    key = f"year={year:04d}"
    return [Job("bookings", key, partial(read_bookings, root / key, year))]
