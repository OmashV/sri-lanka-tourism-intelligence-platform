"""Publish and verify a real snapshot using loopback-only disposable services."""

import os
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from run_database_check import CI_PASSWORD, build_dbt
from snapshot_fixture import YEAR, write_sources
from sqlalchemy import URL, text

from src.database.connection import database_url, get_engine
from src.database.init_db import initialize
from src.loading.audit import load_tables, run_loading
from src.loading.load_bookings import booking_jobs
from src.loading.load_tourism import tourism_jobs
from src.loading.load_weather import weather_jobs
from src.storage.config import StorageConfig
from src.storage.export_parquet import (
    check_source_lineage,
    export_relations,
    guard_warehouse_export,
    reconcile_warehouse,
    warehouse_snapshot,
)
from src.storage.init_buckets import init_buckets
from src.storage.manifest import manifest_key, read_manifest
from src.storage.publish_snapshot import publish_objects, upload_objects
from src.storage.s3_client import create_s3_client
from src.storage.sync_files import PROJECT_ROOT, stage_sources
from src.storage.verify_snapshot import verify_snapshot

DATABASE = "tourism_lake_ci"
ROLE = "tourism_lake_ci_runner"
BUCKETS = ("tourism-test-bronze", "tourism-test-silver", "tourism-test-gold")


@unittest.skipUnless(
    os.environ.get("TOURISM_DISPOSABLE_LAKE") == "1",
    "Run with the disposable storage/integration/compose.e2e.yaml overlay",
)
class TestWarehouseToLake(unittest.TestCase):
    def test_publish_verified_dbt_snapshot_and_skip_identical_objects(self):
        expected_url = URL.create("postgresql+psycopg", ROLE, CI_PASSWORD, "127.0.0.1", 5432, DATABASE)
        self.assertEqual(database_url(), expected_url)
        engine = get_engine()
        self.addCleanup(engine.dispose)
        with engine.connect() as connection:
            self.assertTrue(
                connection.scalar(
                    text("""
                SELECT inet_server_addr() = '127.0.0.1'::inet
                    AND current_database() = 'tourism_lake_ci'
                    AND current_setting('server_version_num')::int / 10000 = 17
                    AND session_user = 'tourism_lake_ci_runner' AND current_user = session_user
                    AND pg_get_userbyid(datdba) = session_user
                    AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                             OR rolinherit)
                    AND NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'tourism_dw')
                FROM pg_roles, pg_database WHERE rolname = session_user AND datname = current_database()
            """)
                )
            )
        initialize(engine)

        with TemporaryDirectory(prefix="lake-fixture-") as temp:
            root = Path(temp)
            paths = write_sources(root / "sources")
            jobs = {
                "tourism": partial(tourism_jobs, root=paths.tourism, config=paths.approvals),
                "weather": partial(weather_jobs, root=paths.weather, locations_path=paths.locations),
                "bookings": partial(booking_jobs, root=paths.bookings),
            }
            self.assertEqual(run_loading(engine, load_tables(engine), "all", YEAR, jobs), 0)
            counts = build_dbt(
                "/opt/tourism/venvs/dbt/bin/dbt",
                PROJECT_ROOT / "dbt",
                root / "dbt",
                port="5432",
                role=ROLE,
                database=DATABASE,
                password=CI_PASSWORD,
            )
            self.assertEqual((counts["model"], counts["seed"]), (16, 1))

            workspace = root / "snapshot"
            objects, schemas, locations, audit = stage_sources(YEAR, workspace, BUCKETS, paths)
            with warehouse_snapshot() as connection:
                guard_warehouse_export(connection)
                check_source_lineage(connection, YEAR, audit)
                metrics = reconcile_warehouse(connection, YEAR, locations)
                tables, table_schemas = export_relations(connection, YEAR, workspace, BUCKETS)
            self.assertEqual(len(locations), 5)
            self.assertEqual(len(tables), 16)
            self.assertEqual(
                metrics,
                dict(
                    weather_facts=1830,
                    tourism_facts=12,
                    booking_facts=12,
                    tourist_arrivals=1200,
                    realized_revenue_usd="603.00",
                ),
            )
            objects.extend(tables)
            schemas.update(table_schemas)

            settings = StorageConfig(
                "local",
                endpoint_url="http://127.0.0.1:8333",
                buckets=BUCKETS,
                access_key=os.environ["LOCAL_S3_ACCESS_KEY"],
                secret_key=os.environ["LOCAL_S3_SECRET_KEY"],
            )
            with closing(create_s3_client(settings)) as client:
                self.assertEqual(init_buckets(client, BUCKETS), list(BUCKETS))
                key = publish_objects(client, YEAR, locations, BUCKETS, objects, schemas, metrics)
                manifest = read_manifest(client, BUCKETS[2], YEAR, None)
                self.assertEqual(key, manifest_key(YEAR, manifest.snapshot_id))
                self.assertEqual(manifest.metrics, metrics)
                self.assertEqual(manifest.schemas, schemas)
                self.assertCountEqual(manifest.entries, [item.entry for item in objects])
                self.assertEqual(verify_snapshot(client, BUCKETS, YEAR), manifest.snapshot_id)
                self.assertEqual(upload_objects(client, objects), 0)

                # Corrupt a newly published fixture object without changing its length or checksum metadata.
                item = tables[0]
                body = item.file.read_bytes()
                client.put_object(
                    Bucket=item.entry.bucket,
                    Key=item.entry.key,
                    Body=bytes([body[0] ^ 1]) + body[1:],
                    Metadata={"sha256": item.entry.sha256},
                )
                with self.assertRaisesRegex(ValueError, "Downloaded bytes disagree with the manifest"):
                    verify_snapshot(client, BUCKETS, YEAR, manifest.snapshot_id)
