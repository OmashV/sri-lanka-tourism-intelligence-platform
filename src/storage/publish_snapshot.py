"""Publish a verified Bronze, Silver and Gold snapshot to local SeaweedFS."""

import argparse
import logging
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError

from .config import load_config
from .export_parquet import (
    WarehouseBuildPending,
    check_source_lineage,
    export_relations,
    guard_warehouse_export,
    reconcile_warehouse,
    warehouse_snapshot,
)
from .manifest import Manifest, commit_manifest
from .s3_client import create_s3_client
from .sync_files import LocalObject, stage_sources, sync_object
from .verify_snapshot import check_parquet, reporting_year, validate_inventory, verify_objects

LOGGER = logging.getLogger(__name__)


def prepare_snapshot(year: int, workspace: Path, buckets: tuple[str, str, str]):
    objects, schemas, locations, audit = stage_sources(year, workspace, buckets)
    with warehouse_snapshot() as connection:
        guard_warehouse_export(connection)
        check_source_lineage(connection, year, audit)
        metrics = reconcile_warehouse(connection, year, locations)
        tables, table_schemas = export_relations(connection, year, workspace, buckets)
    for table in tables:
        with table.file.open("rb") as file:
            check_parquet(file, table.entry, table_schemas[table.entry.dataset], metrics)
    objects.extend(tables)
    schemas.update(table_schemas)
    validate_inventory(year, locations, [item.entry for item in objects], buckets)
    return objects, schemas, locations, metrics


def upload_objects(client: BaseClient, objects: list[LocalObject]) -> int:
    return sum(sync_object(client, item) for item in objects)


def publish_objects(
    client: BaseClient,
    year: int,
    locations: tuple[str, ...],
    buckets: tuple[str, str, str],
    objects: list[LocalObject],
    schemas: dict,
    metrics: dict,
) -> str:
    entries = [item.entry for item in objects]
    validate_inventory(year, locations, entries, buckets)
    uploaded = upload_objects(client, objects)
    verify_objects(client, entries, schemas, metrics)
    manifest = Manifest.create(year, locations, schemas, metrics, entries)
    key = commit_manifest(client, buckets[2], manifest)
    LOGGER.info(
        "Committed %s after verifying %s objects (%s uploaded, %s reused).",
        key,
        len(objects),
        uploaded,
        len(objects) - uploaded,
    )
    return key


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=reporting_year, required=True)
    parser.add_argument(
        "--dry-run", action="store_true", help="validate sources and export to temporary disk only"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        settings = load_config()
        settings.require_local()
        with TemporaryDirectory(prefix="tourism-lake-") as directory:
            objects, schemas, locations, metrics = prepare_snapshot(
                args.year, Path(directory), settings.buckets
            )
            if args.dry_run:
                LOGGER.info(
                    "Dry-run validated %s objects and %s warehouse relations for %s.",
                    len(objects),
                    sum(item.entry.format == "parquet" for item in objects),
                    args.year,
                )
            else:
                with closing(create_s3_client(settings)) as client:
                    publish_objects(client, args.year, locations, settings.buckets, objects, schemas, metrics)
            LOGGER.info("Warehouse reconciliation for %s %s", args.year, metrics)
    except WarehouseBuildPending as error:
        LOGGER.error("%s", error)
        return 1
    except SQLAlchemyError:
        LOGGER.error(
            "Warehouse preflight or export failed. Check PostgreSQL availability, schemas and read permissions."
        )
        return 1
    except (BotoCoreError, ClientError) as error:
        LOGGER.error("Local S3 publication failed (%s).", type(error).__name__)
        return 1
    except (ValueError, OSError, pa.ArrowException) as error:
        LOGGER.error("Snapshot publication failed. %s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
