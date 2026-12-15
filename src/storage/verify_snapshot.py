"""Verify a completed local lake snapshot against its objects and PostgreSQL."""

import argparse
import logging
from contextlib import closing
from decimal import Decimal, localcontext
from tempfile import TemporaryFile

import pyarrow as pa
import pyarrow.parquet as pq
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError

from .config import load_config
from .export_parquet import (
    REFERENCE_2025,
    RELATIONS,
    arrow_description,
    numeric_metrics_match,
    reconcile_warehouse,
    warehouse_snapshot,
)
from .manifest import Entry, read_manifest
from .s3_client import create_s3_client
from .sync_files import SOURCE_DATASETS, source_inventory, stream_hash

LOGGER = logging.getLogger(__name__)
WAREHOUSE_COUNTS = {
    "silver.stg_weather_daily": "weather_facts",
    "gold.fact_weather_daily": "weather_facts",
    "silver.stg_tourism_arrivals": "tourism_facts",
    "gold.fact_tourism_arrivals": "tourism_facts",
    "silver.stg_bookings": "booking_facts",
    "gold.fact_bookings": "booking_facts",
}
MEASURES = {
    "silver.stg_tourism_arrivals": ("total_arrivals", "tourist_arrivals"),
    "silver.stg_tourism_monthly_summary": ("summary_total_arrivals", "tourist_arrivals"),
    "gold.fact_tourism_arrivals": ("total_arrivals", "tourist_arrivals"),
    "gold.mart_tourism_monthly": ("total_arrivals", "tourist_arrivals"),
    "gold.mart_tourism_country_annual": ("total_arrivals", "tourist_arrivals"),
    "silver.stg_bookings": ("realized_revenue_usd", "realized_revenue_usd"),
    "gold.fact_bookings": ("realized_revenue_usd", "realized_revenue_usd"),
    "gold.mart_booking_monthly_location": ("realized_revenue_usd", "realized_revenue_usd"),
}
CHECK_SYNTHETIC = {"silver.stg_bookings", "gold.fact_bookings", "gold.dim_hotel"}


def validate_inventory(year: int, locations: tuple[str, ...], entries, buckets: tuple[str, str, str]) -> None:
    inventory = source_inventory(year, locations)
    specifications = SOURCE_DATASETS.copy()
    for relation in RELATIONS:
        inventory[relation.dataset] = {relation.path(year)}
        tier = 1 if relation.layer == "silver" else 2
        specifications[relation.dataset] = tier, "parquet", relation.synthetic
    remaining = {(dataset, path) for dataset, paths in inventory.items() for path in paths}
    for entry in entries:
        item = entry.dataset, entry.path
        if item not in remaining:
            raise ValueError(f"Unexpected or duplicated snapshot partition {entry.dataset}/{entry.path}.")
        remaining.remove(item)
        tier, format, synthetic = specifications[entry.dataset]
        if (entry.bucket, entry.format, entry.synthetic) != (buckets[tier], format, synthetic):
            raise ValueError(f"Unexpected bucket, format or synthetic designation for {entry.dataset}.")
    if remaining:
        dataset, path = min(remaining)
        raise ValueError(f"Missing snapshot partition {dataset}/{path}.")


def check_parquet(file, entry: Entry, schema: dict, metrics: dict) -> None:
    with pq.ParquetFile(file) as parquet:
        if arrow_description(parquet.schema_arrow) != schema or parquet.metadata.num_rows != entry.rows:
            raise ValueError(f"Parquet schema or record count differs from the manifest for {entry.dataset}.")
        for group in range(parquet.metadata.num_row_groups):
            metadata = parquet.metadata.row_group(group)
            if any(metadata.column(column).compression != "SNAPPY" for column in range(metadata.num_columns)):
                raise ValueError(f"Unexpected Parquet compression for {entry.dataset}.")
        if entry.dataset in WAREHOUSE_COUNTS and entry.rows != metrics[WAREHOUSE_COUNTS[entry.dataset]]:
            raise ValueError(f"Parquet row count disagrees with PostgreSQL for {entry.dataset}.")
        measure = MEASURES.get(entry.dataset)
        columns = [measure[0]] if measure else []
        synthetic = entry.dataset in CHECK_SYNTHETIC
        if synthetic:
            columns.append("is_synthetic")
        if columns:
            with localcontext() as context:
                context.prec = 100
                total = Decimal(0)
                for batch in parquet.iter_batches(columns=columns):
                    if synthetic and any(
                        flag is not True for flag in batch.column("is_synthetic").to_pylist()
                    ):
                        raise ValueError(f"Synthetic designation missing in {entry.dataset}.")
                    if measure:
                        total += sum(
                            (
                                Decimal(value)
                                for value in batch.column(measure[0]).to_pylist()
                                if value is not None
                            ),
                            start=Decimal(0),
                        )
                if measure and total != Decimal(str(metrics[measure[1]])):
                    raise ValueError(f"Parquet totals disagree with PostgreSQL for {entry.dataset}.")


def verify_objects(client: BaseClient, entries, schemas: dict, metrics: dict) -> None:
    for entry in entries:
        with TemporaryFile() as file:
            with closing(client.get_object(Bucket=entry.bucket, Key=entry.key)["Body"]) as body:
                digest, size = stream_hash(
                    body, file if entry.format == "parquet" else None, max_bytes=entry.size
                )
            if (digest, size) != (entry.sha256, entry.size):
                raise ValueError(
                    f"Downloaded bytes disagree with the manifest for {entry.dataset}/{entry.path}."
                )
            if entry.format == "parquet":
                file.seek(0)
                check_parquet(file, entry, schemas[entry.dataset], metrics)


def verify_snapshot(
    client: BaseClient, buckets: tuple[str, str, str], year: int, snapshot_id: str | None = None
) -> str:
    manifest = read_manifest(client, buckets[2], year, snapshot_id)
    validate_inventory(year, manifest.locations, manifest.entries, buckets)
    if year == 2025 and not numeric_metrics_match(manifest.metrics, REFERENCE_2025):
        raise ValueError("Manifest metrics disagree with the 2025 reference.")
    verify_objects(client, manifest.entries, manifest.schemas, manifest.metrics)
    with warehouse_snapshot() as connection:
        current = reconcile_warehouse(connection, year, manifest.locations)
    if not numeric_metrics_match(manifest.metrics, current):
        raise ValueError("The snapshot's metrics differ from the current PostgreSQL reporting year.")
    return manifest.snapshot_id


def reporting_year(value: str) -> int:
    year = int(value)
    if not 1000 <= year <= 9998:
        raise argparse.ArgumentTypeError("use a reporting year between 1000 and 9998")
    return year


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=reporting_year, required=True)
    parser.add_argument("--snapshot-id", help="verify a specific committed snapshot")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        settings = load_config()
        settings.require_local()
        with closing(create_s3_client(settings)) as client:
            snapshot_id = verify_snapshot(client, settings.buckets, args.year, args.snapshot_id)
    except SQLAlchemyError:
        LOGGER.error(
            "Warehouse verification failed. Check PostgreSQL availability, schemas and read permissions."
        )
        return 1
    except (BotoCoreError, ClientError) as error:
        LOGGER.error("Local S3 verification failed (%s).", type(error).__name__)
        return 1
    except (ValueError, OSError, pa.ArrowException) as error:
        LOGGER.error("Snapshot verification failed. %s", error)
        return 1
    LOGGER.info("Verified snapshot %s against its downloaded objects and PostgreSQL.", snapshot_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
