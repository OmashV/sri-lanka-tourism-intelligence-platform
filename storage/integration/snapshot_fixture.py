"""Deterministic synthetic partitions for the isolated warehouse-to-lake test."""

import csv
import json
from calendar import monthrange

from src.ingestion.extract_tourism import (
    COUNTRY_CSV,
    COUNTRY_FIELDS,
    QUALITY_MARKER,
    SUMMARY_CSV,
    SUMMARY_FIELDS,
)
from src.ingestion.extract_weather import load_locations
from src.ingestion.generate_bookings import BOOKING_FIELDS
from src.storage.sync_files import PROJECT_ROOT, SourcePaths

YEAR = 2096
MONTHS = range(1, 13)


def write_csv(path, fields, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerow(row)


def write_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def blank_pdf():
    """A one-page PDF for archive and lineage checks."""
    contents = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(
        (
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] >>",
        ),
        1,
    ):
        offsets.append(len(contents))
        contents.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(contents)
    contents.extend(b"xref\n0 4\n0000000000 65535 f \n")
    for offset in offsets:
        contents.extend(f"{offset:010d} 00000 n \n".encode())
    contents.extend(f"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return contents


def tourism_month(paths, month, partition, pdf_bytes):
    pdf = paths.pdfs / partition / "arrivals.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(pdf_bytes)
    common = dict(
        year=YEAR,
        month=month,
        source_file=pdf.relative_to(PROJECT_ROOT).as_posix()
        if pdf.is_relative_to(PROJECT_ROOT)
        else pdf.as_posix(),
        source_page=1,
        arrivals_by_air=96,
        arrivals_by_sea=4,
        total_arrivals=100,
        previous_year_arrivals=80,
        yoy_change_pct="25.00",
        ytd_arrivals=100 * month,
        previous_year_ytd_arrivals=80 * month,
        ytd_change_pct="25.00",
    )
    detail = dict(
        common,
        region="Asia & Pacific",
        subregion="South Asia",
        country="India",
        is_other="false",
        source_country_name="India",
    )
    summary = dict(
        common,
        ytd_derived_from_monthly="true",
        summary_total_arrivals=100,
        summary_previous_year_arrivals=80,
        summary_yoy_change_pct="25.00",
        summary_source_page=1,
    )
    destination = paths.tourism / partition
    write_csv(destination / COUNTRY_CSV, COUNTRY_FIELDS, detail)
    write_csv(destination / SUMMARY_CSV, SUMMARY_FIELDS, summary)
    write_json(
        destination / QUALITY_MARKER,
        dict(
            year=YEAR,
            month=month,
            status="PASS",
            detailed_record_count=1,
            source_file=common["source_file"],
            country_table_pages=[1],
            monthly_summary=summary,
            checks={
                rule: {"PASS": 1, "WARNING": 0, "ERROR": 0}
                for rule in (
                    "duplicate_detail",
                    "detail_air_plus_sea",
                    "national_detail_monthly",
                    "national_monthly_summary",
                )
            },
            issues=[],
        ),
    )


def weather_month(paths, locations, month, partition):
    days = monthrange(YEAR, month)[1]
    document = {
        "timezone": "Asia/Colombo",
        "daily_units": {
            "time": "iso8601",
            "temperature_2m_max": "\u00b0C",
            "temperature_2m_min": "\u00b0C",
            "precipitation_sum": "mm",
        },
        "daily": {
            "time": [f"{YEAR}-{month:02d}-{day:02d}" for day in range(1, days + 1)],
            "temperature_2m_max": [30.25] * days,
            "temperature_2m_min": [20] * days,
            "precipitation_sum": [None] + [2.5] * (days - 1),
        },
    }
    for location in locations:
        write_json(paths.weather / f"location={location.name}" / partition / "weather.json", document)


def booking_month(paths, month, partition):
    status, payment = ("completed", "paid") if month % 2 else ("cancelled", "not_charged")
    write_csv(
        paths.bookings / partition / "bookings.csv",
        BOOKING_FIELDS,
        dict(
            booking_id=f"B-{YEAR}-{month:06d}",
            booking_date=f"{YEAR}-{month:02d}-01",
            check_in_date=f"{YEAR}-{month:02d}-10",
            check_out_date=f"{YEAR}-{month:02d}-12",
            destination="colombo",
            hotel_id="CI-colombo-01",
            country="India",
            room_type="standard",
            booking_channel="direct",
            guests=2,
            rooms=1,
            nights=2,
            nightly_rate_usd="50.25",
            total_amount_usd="100.50",
            booking_status=status,
            payment_status=payment,
            is_synthetic="true",
        ),
    )


def write_sources(root):
    paths = SourcePaths(
        pdfs=root / "pdf", tourism=root / "tourism", weather=root / "weather", bookings=root / "bookings"
    )
    pdf = blank_pdf()
    locations = load_locations(paths.locations)
    for month in MONTHS:
        partition = f"year={YEAR}/month={month:02d}"
        tourism_month(paths, month, partition, pdf)
        weather_month(paths, locations, month, partition)
        booking_month(paths, month, partition)
    write_json(
        paths.bookings / f"year={YEAR}" / "dataset_metadata.json",
        dict(
            year=YEAR,
            is_synthetic=True,
            record_count=12,
            seed=42,
            reference_date=f"{YEAR}-12-31",
            monthly=[dict(month=month, bookings=1) for month in MONTHS],
            hotels=[dict(hotel_id="CI-colombo-01", destination="colombo")],
            simulation_config={},
            simulation_assumptions={"source": "CI fixture"},
        ),
    )
    return paths
