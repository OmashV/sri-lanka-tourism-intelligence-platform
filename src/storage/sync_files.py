"""Validate configured source partitions and synchronize immutable S3 objects."""

import csv
import os
import stat
from calendar import monthrange
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO

import pypdfium2
from botocore.client import BaseClient
from botocore.exceptions import ClientError

from src.ingestion.extract_tourism import COUNTRY_CSV, QUALITY_MARKER, RAW_DIR, SUMMARY_CSV
from src.ingestion.extract_weather import LOCATIONS_FILE, load_locations
from src.ingestion.extract_weather import OUTPUT_DIR as WEATHER_ROOT
from src.ingestion.generate_bookings import CONFIG_FILE
from src.ingestion.generate_bookings import OUTPUT_DIR as BOOKING_ROOT
from src.ingestion.tourism_paths import LEGACY_TOURISM_DIR, PROJECT_ROOT, resolve_tourism_output_dir
from src.loading.common import InvalidSource, SourceFile, fingerprint
from src.loading.load_bookings import read_bookings
from src.loading.load_tourism import tourism_jobs
from src.loading.load_weather import read_weather
from src.loading.snapshot_checks import WEATHER_UNITS

from .manifest import FORMATS, Entry, content_key, object_key

CHUNK_SIZE = 1024 * 1024
MONTHS = range(1, 13)
SOURCE_DATASETS = {
    "sltda_pdfs": (0, "pdf", False),
    "open_meteo_weather": (0, "json", False),
    "booking_source": (0, "csv", True),
    "booking_metadata": (0, "json", True),
    "tourism_detail_csv": (1, "csv", False),
    "tourism_summary_csv": (1, "csv", False),
    "tourism_quality_reports": (1, "json", False),
}
DOCUMENT_SCHEMAS = {
    "sltda_pdfs": {"document": "SLTDA monthly arrivals report PDF"},
    "open_meteo_weather": {"document": "Open-Meteo daily archive response"},
    "booking_metadata": {"document": "Booking simulation dataset metadata"},
    "tourism_quality_reports": {"document": "Tourism extraction quality report"},
}


@dataclass(frozen=True)
class LocalObject:
    file: Path
    entry: Entry


@dataclass(frozen=True)
class SourcePaths:
    pdfs: Path = RAW_DIR
    weather: Path = WEATHER_ROOT
    bookings: Path = BOOKING_ROOT
    tourism: Path = resolve_tourism_output_dir()
    locations: Path = LOCATIONS_FILE
    approvals: Path = CONFIG_FILE


def safe_source(path: Path) -> Path:
    """Reject the legacy tree and links before following any path component."""
    path = Path(os.path.abspath(path))
    if path.is_relative_to(LEGACY_TOURISM_DIR):
        raise InvalidSource("The legacy tourism directory is outside the publication scope.")
    for component in (*reversed(path.parents), path):
        attributes = component.lstat()
        if stat.S_ISLNK(attributes.st_mode) or (
            getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise InvalidSource("Source paths cannot use symbolic links or Windows reparse points.")
    return path


def stream_hash(
    source: BinaryIO, destination: BinaryIO | None = None, *, max_bytes: int | None = None
) -> tuple[str, int]:
    checksum = sha256()
    size = 0
    while chunk := source.read(CHUNK_SIZE):
        size += len(chunk)
        if max_bytes is not None and size > max_bytes:
            raise ValueError("Object exceeds the expected byte length.")
        checksum.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return checksum.hexdigest(), size


def local_object(
    file: Path,
    dataset: str,
    bucket: str,
    path: str,
    format: str,
    lineage: str,
    *,
    rows: int | None,
    synthetic: bool,
) -> LocalObject:
    with file.open("rb") as source:
        checksum, size = stream_hash(source)
    return LocalObject(
        file,
        Entry(
            dataset,
            bucket,
            path,
            content_key(dataset, path, checksum),
            checksum,
            size,
            rows,
            format,
            lineage,
            synthetic,
        ),
    )


def source_inventory(year: int, locations: tuple[str, ...]) -> dict[str, set[str]]:
    period = f"year={year:04d}"
    months = [f"{period}/month={month:02d}" for month in MONTHS]
    return {
        "sltda_pdfs": {f"{month}/arrivals.pdf" for month in months},
        "open_meteo_weather": {
            f"location={location}/{month}/weather.json" for location in locations for month in months
        },
        "booking_source": {f"{month}/bookings.csv" for month in months},
        "booking_metadata": {f"{period}/dataset_metadata.json"},
        "tourism_detail_csv": {f"{month}/{COUNTRY_CSV}" for month in months},
        "tourism_summary_csv": {f"{month}/{SUMMARY_CSV}" for month in months},
        "tourism_quality_reports": {f"{month}/{QUALITY_MARKER}" for month in months},
    }


def stage_sources(
    year: int, destination: Path, buckets: tuple[str, str, str], paths: SourcePaths = SourcePaths()
):
    """Stage exact validated bytes and record the audit fingerprints for the warehouse."""
    raw_pdfs, weather, bookings, tourism = map(
        safe_source, (paths.pdfs, paths.weather, paths.bookings, paths.tourism)
    )
    locations = tuple(sorted(location.name for location in load_locations(safe_source(paths.locations))))
    approvals = safe_source(paths.approvals)
    entries: list[LocalObject] = []
    schemas = DOCUMENT_SCHEMAS.copy()
    audit: dict[tuple[str, str], tuple[str, int]] = {}
    period = f"year={year:04d}"

    def stage(
        dataset: str, root: Path, file: Path, rows: int | None = None, validated: SourceFile | None = None
    ) -> Path:
        path = object_key(file.relative_to(root).as_posix())
        tier, format, synthetic = SOURCE_DATASETS[dataset]
        saved = destination / dataset / path
        saved.parent.mkdir(parents=True, exist_ok=True)
        with safe_source(file).open("rb") as source, saved.open("xb") as target:
            if format == "pdf":
                if source.read(5) != b"%PDF-":
                    raise InvalidSource(f"Invalid PDF header for {path}.")
                source.seek(0)
            checksum, size = stream_hash(source, target)
        if validated is not None and checksum != validated.sha256:
            raise InvalidSource(f"Source file {path} changed after validation.")
        if format == "csv":
            columns = {"columns": next(csv.reader(validated.text.splitlines()))}
            if schemas.setdefault(dataset, columns) != columns:
                raise InvalidSource(f"CSV header differs within {dataset}.")
        lineage = (
            f"path:{file.relative_to(PROJECT_ROOT).as_posix()}"
            if file.is_relative_to(PROJECT_ROOT)
            else f"partition:{path}"
        )
        entry = Entry(
            dataset,
            buckets[tier],
            path,
            content_key(dataset, path, checksum),
            checksum,
            size,
            rows,
            format,
            lineage,
            synthetic,
        )
        entries.append(LocalObject(saved, entry))
        return saved

    for job in tourism_jobs(year, tourism, approvals):
        directory = tourism / job.key
        for name in (COUNTRY_CSV, SUMMARY_CSV, QUALITY_MARKER):
            safe_source(directory / name)
        snapshot = job.prepare()
        detail, summary, report = snapshot.sources
        pdf = safe_source(raw_pdfs / job.key / "arrivals.pdf")
        expected_lineage = (
            pdf.relative_to(PROJECT_ROOT).as_posix() if pdf.is_relative_to(PROJECT_ROOT) else pdf.as_posix()
        )
        quality = report.json_object()
        if quality["source_file"] != expected_lineage:
            raise InvalidSource(f"PDF lineage does not match the validated report for {job.key}.")
        archived_pdf = stage("sltda_pdfs", raw_pdfs, pdf)
        try:
            with closing(pypdfium2.PdfDocument(archived_pdf)) as document:
                if len(document) < max(map(int, quality["country_table_pages"])):
                    raise InvalidSource(f"PDF is missing pages cited in the quality report for {job.key}.")
        except pypdfium2.PdfiumError as error:
            raise InvalidSource(f"Cannot read the original PDF for {job.key}.") from error
        stage("tourism_detail_csv", tourism, detail.path, len(snapshot.batches[0].rows), detail)
        stage("tourism_summary_csv", tourism, summary.path, 1, summary)
        stage("tourism_quality_reports", tourism, report.path, validated=report)
        audit[("tourism", job.key)] = fingerprint(snapshot.sources), snapshot.records

    for location in locations:
        for month in MONTHS:
            partition = f"location={location}/{period}/month={month:02d}"
            file = safe_source(weather / partition / "weather.json")
            snapshot = read_weather(file, location, year)
            if snapshot.records != monthrange(year, month)[1] or any(
                row[field].strip().lower() not in units
                for row in snapshot.batches[0].rows
                for field, units in WEATHER_UNITS.items()
            ):
                raise InvalidSource(f"Incomplete weather month or unsupported units in {partition}.")
            stage("open_meteo_weather", weather, file, snapshot.records, snapshot.sources[0])
            audit[("weather", partition)] = fingerprint(snapshot.sources), snapshot.records

    directory = safe_source(bookings / period)
    marker = safe_source(directory / "dataset_metadata.json")
    expected_months = {f"month={month:02d}" for month in MONTHS}
    for child in directory.iterdir():
        if child.name.startswith("month=") and child.name not in expected_months:
            raise InvalidSource("The booking snapshot contains an unexpected month partition.")
    for month in MONTHS:
        safe_source(directory / f"month={month:02d}" / "bookings.csv")
    snapshot = read_bookings(directory, year)
    report, *partitions = snapshot.sources
    metadata = report.json_object()
    if not snapshot.records or {int(item["month"]) for item in metadata["monthly"]} != set(MONTHS):
        raise InvalidSource(
            "Expected synthetic booking files for all twelve months and a positive row count."
        )
    if any(hotel["destination"] not in locations for hotel in metadata["hotels"]):
        raise InvalidSource("Booking metadata includes a destination outside the configured locations.")
    stage("booking_metadata", bookings, marker, validated=report)
    counts = {f"month={int(item['month']):02d}": int(item["bookings"]) for item in metadata["monthly"]}
    for source in partitions:
        stage("booking_source", bookings, source.path, counts[source.path.parent.name], source)
    audit[("bookings", period)] = fingerprint(snapshot.sources), snapshot.records
    return entries, schemas, locations, audit


def already_uploaded(client: BaseClient, entry: Entry) -> bool:
    try:
        head = client.head_object(Bucket=entry.bucket, Key=entry.key)
    except ClientError as error:
        if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise
    if head["ContentLength"] != entry.size or head.get("Metadata", {}).get("sha256") != entry.sha256:
        raise ValueError(f"Remote size or SHA-256 metadata conflicts with the immutable key {entry.key}.")
    return True


def sync_object(client: BaseClient, item: LocalObject) -> bool:
    """Return whether a new object was uploaded. Never replace an existing key."""
    entry = item.entry
    if already_uploaded(client, entry):
        return False
    with item.file.open("rb") as source:
        try:
            client.put_object(
                Bucket=entry.bucket,
                Key=entry.key,
                Body=source,
                ContentLength=entry.size,
                ContentType=FORMATS[entry.format],
                Metadata={"sha256": entry.sha256},
                IfNoneMatch="*",
            )
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"412", "PreconditionFailed"} or not already_uploaded(
                client, entry
            ):
                raise
            return False
    return True
