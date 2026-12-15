import json
from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace
from unittest.mock import Mock

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from botocore.exceptions import ClientError
from sqlalchemy.dialects import postgresql

from src.ingestion.tourism_paths import LEGACY_TOURISM_DIR
from src.storage import airflow_snapshot, export_parquet, publish_snapshot, verify_snapshot
from src.storage.config import DEFAULT_BUCKETS, load_config
from src.storage.export_parquet import (
    RELATIONS,
    WarehouseBuildPending,
    arrow_description,
    decimal_type,
    guard_warehouse_export,
    write_parquet,
)
from src.storage.manifest import (
    Manifest,
    commit_manifest,
    manifest_prefix,
    new_snapshot_id,
    object_key,
    read_manifest,
)
from src.storage.sync_files import SOURCE_DATASETS, local_object, safe_source, source_inventory, sync_object

BUCKETS = DEFAULT_BUCKETS
YEAR = 2026
LOCATIONS = ("colombo",)
METRICS = {
    "weather_facts": 1,
    "booking_facts": 1,
    "tourism_facts": 1,
    "tourist_arrivals": 19,
    "realized_revenue_usd": "401.17",
}


def s3_error(status):
    return ClientError(
        {"Error": {"Code": str(status)}, "ResponseMetadata": {"HTTPStatusCode": status}}, "fixture"
    )


class MemoryS3:
    def __init__(self):
        self.objects = {}
        self.modified = {}
        self.fail_put = None
        self.corrupt_downloads = False
        self.events = []

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, Metadata=None, **kwargs):
        if self.fail_put == Key:
            raise s3_error(500)
        assert IfNoneMatch == "*"
        address = Bucket, Key
        if address in self.objects:
            raise s3_error(412)
        data = Body if isinstance(Body, bytes) else Body.read()
        self.objects[address] = data, Metadata or {}
        self.modified[address] = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(
            seconds=len(self.events)
        )
        self.events.append(("PUT", Key))

    def head_object(self, *, Bucket, Key):
        try:
            data, metadata = self.objects[Bucket, Key]
        except KeyError:
            raise s3_error(404) from None
        return {"ContentLength": len(data), "Metadata": metadata, "ETag": '"unused"'}

    def get_object(self, *, Bucket, Key):
        self.events.append(("GET", Key))
        data, _ = self.objects[Bucket, Key]
        if self.corrupt_downloads and Key.startswith("objects/"):
            data = bytes([data[0] ^ 1]) + data[1:]
        return {"Body": BytesIO(data)}

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        return SimpleNamespace(paginate=self.pages)

    def pages(self, *, Bucket, Prefix):
        keys = [key for bucket, key in self.objects if bucket == Bucket and key.startswith(Prefix)]
        return [
            {"Contents": [{"Key": key, "LastModified": self.modified[Bucket, key]}]} for key in reversed(keys)
        ]


@pytest.fixture
def snapshot_files(tmp_path):
    artifacts, schemas = [], {}
    sample = tmp_path / "source"
    sample.write_bytes(b"sample source\n")
    for dataset, paths in source_inventory(YEAR, LOCATIONS).items():
        tier, format, synthetic = SOURCE_DATASETS[dataset]
        schemas[dataset] = {"fixture": True}
        for path in sorted(paths):
            artifacts.append(
                local_object(
                    sample,
                    dataset,
                    BUCKETS[tier],
                    path,
                    format,
                    "fixture",
                    rows=1 if format == "csv" else None,
                    synthetic=synthetic,
                )
            )
    for relation in RELATIONS:
        file = tmp_path / (relation.name + ".parquet")
        dataset = relation.dataset
        columns = {"key": pa.array([1], type=pa.int64())}
        if dataset in verify_snapshot.CHECK_SYNTHETIC:
            columns["is_synthetic"] = pa.array([True])
        if dataset in verify_snapshot.MEASURES:
            column, metric = verify_snapshot.MEASURES[dataset]
            if metric == "realized_revenue_usd":
                columns[column] = pa.array([Decimal(METRICS[metric])], type=pa.decimal128(12, 2))
            else:
                columns[column] = pa.array([METRICS[metric]], type=pa.int64())
        table = pa.table(columns)
        pq.write_table(table, file, compression="snappy")
        schemas[dataset] = arrow_description(table.schema)
        bucket = BUCKETS[1 if relation.layer == "silver" else 2]
        artifacts.append(
            local_object(
                file,
                dataset,
                bucket,
                relation.path(YEAR),
                "parquet",
                "fixture",
                rows=1,
                synthetic=relation.synthetic,
            )
        )
    return artifacts, schemas


def test_hash_and_size_skip_existing_and_changed_source_uses_new_key(tmp_path):
    client = MemoryS3()
    file = tmp_path / "input.csv"
    file.write_bytes(b"one\n")
    item = local_object(
        file,
        "booking_source",
        BUCKETS[0],
        "year=2026/month=01/bookings.csv",
        "csv",
        "fixture",
        rows=1,
        synthetic=True,
    )
    assert sync_object(client, item)
    assert not sync_object(client, item)
    file.write_bytes(b"two\n")
    changed = local_object(
        file, item.entry.dataset, item.entry.bucket, item.entry.path, "csv", "fixture", rows=1, synthetic=True
    )
    assert changed.entry.size == item.entry.size
    assert changed.entry.sha256 != item.entry.sha256 and changed.entry.key != item.entry.key
    assert sync_object(client, changed)
    assert client.objects[BUCKETS[0], item.entry.key][0] == b"one\n"
    client.objects[BUCKETS[0], changed.entry.key][1]["sha256"] = item.entry.sha256
    with pytest.raises(ValueError, match="metadata conflicts"):
        sync_object(client, changed)


def test_partial_upload_and_failed_download_do_not_publish_manifest(snapshot_files):
    objects, schemas = snapshot_files
    client = MemoryS3()
    client.fail_put = objects[2].entry.key
    with pytest.raises(ClientError):
        publish_snapshot.publish_objects(client, YEAR, LOCATIONS, BUCKETS, objects, schemas, METRICS)
    assert len(client.objects) == 2
    with pytest.raises(ValueError, match="No completed snapshot"):
        read_manifest(client, BUCKETS[2], YEAR, None)
    client.fail_put = None
    client.corrupt_downloads = True
    with pytest.raises(ValueError, match="Downloaded bytes"):
        publish_snapshot.publish_objects(client, YEAR, LOCATIONS, BUCKETS, objects, schemas, METRICS)
    assert len(client.objects) == len(objects)
    assert all(key.startswith("objects/") for _, key in client.objects)


def test_manifest_is_last_and_a_failed_correction_keeps_prior_snapshot(snapshot_files, tmp_path, monkeypatch):
    objects, schemas = snapshot_files
    client = MemoryS3()
    key = publish_snapshot.publish_objects(client, YEAR, LOCATIONS, BUCKETS, objects, schemas, METRICS)
    assert client.events[-1] == ("PUT", key)
    assert sum(op == "GET" for op, _ in client.events) == len(objects)
    manifest = read_manifest(client, BUCKETS[2], YEAR, None)
    assert manifest.year == YEAR and len(manifest.entries) == len(objects)
    original = objects[0].entry
    correction = tmp_path / "correction"
    correction.write_bytes(b"corrected source")
    revised = local_object(
        correction,
        original.dataset,
        original.bucket,
        original.path,
        original.format,
        original.lineage,
        rows=original.rows,
        synthetic=original.synthetic,
    )
    client.fail_put = revised.entry.key
    with pytest.raises(ClientError):
        publish_snapshot.publish_objects(
            client, YEAR, LOCATIONS, BUCKETS, [revised, *objects[1:]], schemas, METRICS
        )
    assert read_manifest(client, BUCKETS[2], YEAR, None) == manifest
    client.fail_put = None
    newer_key = publish_snapshot.publish_objects(
        client, YEAR, LOCATIONS, BUCKETS, [revised, *objects[1:]], schemas, METRICS
    )
    assert newer_key != key
    assert len([name for _, name in client.objects if name.startswith(manifest_prefix(YEAR))]) == 2
    assert read_manifest(client, BUCKETS[2], YEAR, manifest.snapshot_id) == manifest
    monkeypatch.setattr(verify_snapshot, "warehouse_snapshot", lambda: nullcontext(None))
    monkeypatch.setattr(verify_snapshot, "reconcile_warehouse", lambda *args: METRICS)
    assert (
        verify_snapshot.verify_snapshot(client, BUCKETS, YEAR)
        == read_manifest(client, BUCKETS[2], YEAR, None).snapshot_id
    )
    monkeypatch.setattr(
        verify_snapshot, "reconcile_warehouse", lambda *args: {**METRICS, "tourist_arrivals": 20}
    )
    with pytest.raises(ValueError, match="current PostgreSQL"):
        verify_snapshot.verify_snapshot(client, BUCKETS, YEAR)


def test_latest_manifest_follows_commit_time_with_a_preallocated_identifier(snapshot_files):
    artifacts, schemas = snapshot_files
    client = MemoryS3()
    publish_snapshot.publish_objects(client, YEAR, LOCATIONS, BUCKETS, artifacts, schemas, METRICS)
    recent = read_manifest(client, BUCKETS[2], YEAR, None)
    earlier_id = new_snapshot_id(datetime.fromisoformat(recent.published_at) - timedelta(days=1))
    assert earlier_id < recent.snapshot_id
    delayed = replace(recent, snapshot_id=earlier_id)
    commit_manifest(client, BUCKETS[2], delayed)
    assert read_manifest(client, BUCKETS[2], YEAR, None) == delayed


@pytest.mark.parametrize(
    "defect", ["version", "duplicate", "content-key", "identity", "inventory", "bucket", "payload"]
)
def test_verifier_rejects_tampered_snapshot_before_warehouse_access(snapshot_files, monkeypatch, defect):
    objects, schemas = snapshot_files
    client = MemoryS3()
    key = publish_snapshot.publish_objects(client, YEAR, LOCATIONS, BUCKETS, objects, schemas, METRICS)
    address = BUCKETS[2], key
    encoded, metadata = client.objects[address]
    original = Manifest.decode(encoded)
    document = json.loads(encoded)
    assert document["version"] == 1
    assert original.encode() == encoded
    assert original.schemas == schemas and original.metrics == METRICS
    entries = sorted((item.entry for item in objects), key=lambda item: (item.dataset, item.path))
    assert original.entries == tuple(entries)

    error = "Invalid snapshot manifest"
    if defect == "version":
        document["version"] = 2
    elif defect == "duplicate":
        document["entries"].append(document["entries"][0])
    elif defect == "content-key":
        document["entries"][0]["sha256"] = "0" * 64
    elif defect == "identity":
        document["year"] = YEAR + 1
        error = "identity does not agree with its key"
    elif defect == "inventory":
        document["entries"].pop(next(i for i, entry in enumerate(entries) if entry.format == "pdf"))
        error = "Missing snapshot partition"
    elif defect == "bucket":
        entry = document["entries"][0]
        entry["bucket"] = next(bucket for bucket in BUCKETS if bucket != entry["bucket"])
        error = "Unexpected bucket"
    else:
        entry = entries[0]
        payload, object_metadata = client.objects[entry.bucket, entry.key]
        client.objects[entry.bucket, entry.key] = bytes([payload[0] ^ 1]) + payload[1:], object_metadata
        error = "Downloaded bytes disagree"
    client.objects[address] = json.dumps(document).encode(), metadata

    warehouse = Mock(side_effect=AssertionError("Invalid snapshots must fail before accessing PostgreSQL"))
    monkeypatch.setattr(verify_snapshot, "warehouse_snapshot", warehouse)
    with pytest.raises(ValueError, match=error):
        verify_snapshot.verify_snapshot(client, BUCKETS, YEAR, original.snapshot_id)
    warehouse.assert_not_called()


def test_airflow_storage_reads_scheduler_secret_with_internal_local_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(airflow_snapshot, "ROOT", tmp_path)
    secret = tmp_path / "storage-secret"
    secret.write_text(
        "S3_ENDPOINT_URL=http://127.0.0.1:8333\n"
        "LOCAL_S3_ACCESS_KEY=fixture-key\nLOCAL_S3_SECRET_KEY=fixture-secret\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(airflow_snapshot, "CREDENTIALS", secret)
    for name in ("LOCAL_S3_ACCESS_KEY", "LOCAL_S3_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("S3_BACKEND", "local")
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://seaweedfs:8333")
    monkeypatch.setenv("DB_HOST", "postgres")
    monkeypatch.setenv("DB_PORT", "5432")
    config = airflow_snapshot.storage_settings()
    assert config.endpoint_url == "http://seaweedfs:8333"
    assert config.access_key == "fixture-key" and config.secret_key == "fixture-secret"
    monkeypatch.setenv("S3_BACKEND", "aws")
    with pytest.raises(ValueError, match="local SeaweedFS endpoint"):
        airflow_snapshot.storage_settings()


def test_airflow_storage_phase_rejects_aws_before_client_or_warehouse(monkeypatch):
    monkeypatch.setenv("S3_BACKEND", "aws")
    monkeypatch.setenv("S3_ENDPOINT_URL", airflow_snapshot.ENDPOINT)
    create_client = Mock()
    prepare_snapshot = Mock()
    monkeypatch.setattr(airflow_snapshot, "create_s3_client", create_client)
    monkeypatch.setattr(airflow_snapshot, "prepare_snapshot", prepare_snapshot)
    for phase in airflow_snapshot.PHASES:
        assert airflow_snapshot.main([phase, "--year", str(YEAR), "--run-key", "a" * 64]) == 2
    create_client.assert_not_called()
    prepare_snapshot.assert_not_called()


def test_parquet_preserves_exact_money_dates_keys_boolean_and_null(tmp_path):
    schema = pa.schema(
        [
            pa.field("key", pa.int64(), nullable=False),
            pa.field("day", pa.date32()),
            pa.field("money", decimal_type(18, 4)),
            pa.field("is_synthetic", pa.bool_()),
            pa.field("rainfall", decimal_type(3, 2)),
        ]
    )
    rows = [
        {
            "key": 2**60,
            "day": date(2025, 12, 31),
            "money": Decimal("999999999999999999.0101"),
            "is_synthetic": True,
            "rainfall": None,
        }
    ]
    path = tmp_path / "typed.parquet"
    assert write_parquet(path, schema, [rows]) == 1
    assert pq.read_table(path).to_pylist() == rows
    item = local_object(
        path, "gold.some_table", BUCKETS[2], "full/data.parquet", "parquet", "fixture", rows=1, synthetic=True
    )
    with path.open("rb") as file:
        verify_snapshot.check_parquet(file, item.entry, arrow_description(schema), METRICS)
    with path.open("rb") as file, pytest.raises(ValueError, match="schema or record count"):
        verify_snapshot.check_parquet(file, replace(item.entry, rows=2), arrow_description(schema), METRICS)
    with path.open("rb") as file, pytest.raises(ValueError, match="schema or record count"):
        verify_snapshot.check_parquet(file, item.entry, {"columns": []}, METRICS)


def test_warehouse_export_keeps_scoped_postgresql_types_and_exact_values(monkeypatch, tmp_path):
    relation = next(relation for relation in RELATIONS if relation.dataset == "gold.fact_bookings")
    monkeypatch.setattr(export_parquet, "RELATIONS", (relation,))
    columns = Mock()
    columns.all.return_value = [
        ("booking_id", "uuid", "NO"),
        ("check_in_date", "date", "NO"),
        ("realized_revenue_usd", "numeric", "YES"),
        ("is_synthetic", "bool", "NO"),
    ]
    numeric_sizes = Mock()
    numeric_sizes.one.return_value = (36, 4)
    rows = [
        {
            "booking_id": "00000000-0000-0000-0000-000000000001",
            "check_in_date": date(YEAR, 2, 1),
            "realized_revenue_usd": Decimal("123456789012345678901234567890123456.0123"),
            "is_synthetic": True,
        },
        {
            "booking_id": "00000000-0000-0000-0000-000000000002",
            "check_in_date": date(YEAR, 2, 2),
            "realized_revenue_usd": None,
            "is_synthetic": True,
        },
    ]
    result = Mock()
    result.mappings.return_value.partitions.return_value = iter(([rows[0]], [rows[1]]))
    connection = Mock(dialect=postgresql.dialect())
    connection.execute.side_effect = [columns, numeric_sizes, nullcontext(result)]

    (artifact,), schemas = export_parquet.export_relations(connection, YEAR, tmp_path, BUCKETS)

    schema = pa.schema(
        [
            pa.field("booking_id", pa.string(), nullable=False),
            pa.field("check_in_date", pa.date32(), nullable=False),
            pa.field("realized_revenue_usd", pa.decimal256(40, 4)),
            pa.field("is_synthetic", pa.bool_(), nullable=False),
        ]
    )
    assert pq.read_schema(artifact.file) == schema
    assert pq.read_table(artifact.file).to_pylist() == rows
    assert schemas == {relation.dataset: arrow_description(schema)}
    assert (artifact.entry.bucket, artifact.entry.path, artifact.entry.rows) == (
        BUCKETS[2],
        relation.path(YEAR),
        2,
    )
    columns_query, sizing_query, data_query = connection.execute.call_args_list
    assert columns_query.args[1] == {"layer": "gold", "name": "fact_bookings"}
    for query in (sizing_query, data_query):
        assert "WHERE check_in_date >= :first_day AND check_in_date < :next_year" in str(query.args[0])
        assert (query.args[1]["first_day"], query.args[1]["next_year"]) == (
            date(YEAR, 1, 1),
            date(YEAR + 1, 1, 1),
        )
    assert "CAST(booking_id AS text) AS booking_id" in str(data_query.args[0])
    assert str(data_query.args[0]).endswith("ORDER BY booking_id")


@pytest.mark.parametrize(
    "invalid", ["../test", "/test", "month=02//test", "C:/test", r"\\server\share", "year=2025/.", "a%2fb"]
)
def test_normalizes_windows_object_keys_without_accepting_unsafe_paths(invalid):
    assert object_key(r"year=2025\month=02\data.parquet") == "year=2025/month=02/data.parquet"
    with pytest.raises(ValueError):
        object_key(invalid)


def test_legacy_path_is_rejected_before_any_filesystem_access(monkeypatch):
    spy = Mock(side_effect=AssertionError("legacy path was accessed"))
    monkeypatch.setattr(Path, "lstat", spy)
    with pytest.raises(ValueError, match="legacy tourism"):
        safe_source(LEGACY_TOURISM_DIR / "year=2025" / "file.csv")
    spy.assert_not_called()


def test_source_links_are_rejected_before_entering_descendants(monkeypatch, tmp_path):
    real_lstat = Path.lstat
    junction = tmp_path / "junction"
    target = junction / "month=01" / "bookings.csv"

    def lstat(path):
        if path == junction:
            return SimpleNamespace(st_mode=0, st_file_attributes=0x400)
        assert not path.is_relative_to(junction)
        return real_lstat(path)

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(ValueError, match="reparse points"):
        safe_source(target)


def test_dry_run_uses_no_s3_client_or_manifest(monkeypatch, snapshot_files, tmp_path):
    objects, schemas = snapshot_files
    settings = load_config(
        environ={
            "S3_BACKEND": "local",
            "S3_ENDPOINT_URL": "http://127.0.0.1:8333",
            "LOCAL_S3_ACCESS_KEY": "fixture",
            "LOCAL_S3_SECRET_KEY": "fixture",
        },
        env_file=tmp_path / "absent",
    )
    monkeypatch.setattr(publish_snapshot, "load_config", lambda: settings)
    monkeypatch.setattr(
        publish_snapshot, "stage_sources", lambda *args: (list(objects), schemas, LOCATIONS, {})
    )
    monkeypatch.setattr(publish_snapshot, "warehouse_snapshot", lambda: nullcontext(None))
    monkeypatch.setattr(publish_snapshot, "guard_warehouse_export", Mock())
    monkeypatch.setattr(publish_snapshot, "check_source_lineage", Mock())
    monkeypatch.setattr(publish_snapshot, "reconcile_warehouse", lambda *args: METRICS)
    monkeypatch.setattr(publish_snapshot, "export_relations", lambda *args: ([], {}))
    client = Mock()
    commit = Mock()
    monkeypatch.setattr(publish_snapshot, "create_s3_client", client)
    monkeypatch.setattr(publish_snapshot, "commit_manifest", commit)
    assert publish_snapshot.main(["--year", str(YEAR), "--dry-run"]) == 0
    client.assert_not_called()
    commit.assert_not_called()


@pytest.mark.parametrize("module", [publish_snapshot, verify_snapshot])
def test_snapshot_commands_reject_aws_without_connecting(monkeypatch, module):
    monkeypatch.setattr(module, "load_config", lambda: load_config(environ={"S3_BACKEND": "aws"}))
    client = Mock()
    monkeypatch.setattr(module, "create_s3_client", client)
    assert module.main(["--year", str(YEAR)]) == 1
    client.assert_not_called()


@pytest.mark.parametrize("module", [publish_snapshot, verify_snapshot])
def test_snapshot_commands_reject_missing_local_credentials(monkeypatch, tmp_path, module):
    monkeypatch.setattr(
        module,
        "load_config",
        lambda: load_config(
            environ={"S3_BACKEND": "local", "S3_ENDPOINT_URL": "http://127.0.0.1:8333"},
            env_file=tmp_path / "absent",
        ),
    )
    client = Mock()
    monkeypatch.setattr(module, "create_s3_client", client)
    assert module.main(["--year", str(YEAR)]) == 1
    client.assert_not_called()


def test_airflow_workspace_freezes_exports_and_commits_only_verified_objects(
    tmp_path, monkeypatch, snapshot_files
):
    artifacts, schemas = snapshot_files

    def prepare(year, pending, buckets):
        assert (year, buckets) == (YEAR, BUCKETS)
        staged = []
        for item in artifacts:
            file = pending / item.entry.dataset / item.entry.path
            file.parent.mkdir(parents=True, exist_ok=True)
            copyfile(item.file, file)
            staged.append(replace(item, file=file))
        return staged, schemas, LOCATIONS, METRICS

    prepare_once = Mock(side_effect=prepare)
    monkeypatch.setattr(airflow_snapshot, "prepare_snapshot", prepare_once)
    workspace = airflow_snapshot.RunWorkspace(tmp_path, "1" * 64, YEAR, BUCKETS)
    snapshot_id = workspace.initialize()
    assert workspace.initialize() == snapshot_id
    assert airflow_snapshot.RunWorkspace(tmp_path, "2" * 64, YEAR, BUCKETS).initialize() != snapshot_id
    with pytest.raises(ValueError, match="year or buckets changed"):
        airflow_snapshot.RunWorkspace(tmp_path, "1" * 64, 2025, BUCKETS).initialize()
    assert workspace.prepare().snapshot_id == snapshot_id == workspace.prepare().snapshot_id
    prepare_once.assert_called_once()
    client = MemoryS3()
    with pytest.raises(ValueError, match="has not passed object verification"):
        workspace.commit(client)
    assert workspace.upload(client, 0) and all(bucket == BUCKETS[0] for bucket, _ in client.objects)
    assert workspace.upload(client, 0) == 0
    assert workspace.upload(client, 1)
    with pytest.raises(KeyError):
        workspace.verify(client)
    assert workspace.upload(client, 2)
    client.corrupt_downloads = True
    with pytest.raises(ValueError, match="Downloaded bytes"):
        workspace.verify(client)
    with pytest.raises(ValueError, match="has not passed object verification"):
        workspace.commit(client)
    assert all(key.startswith("objects/") for _, key in client.objects)
    client.corrupt_downloads = False
    workspace.verify(client)
    original_put = client.put_object

    def lost_reply(**options):
        original_put(**options)
        raise s3_error(500)

    client.put_object = lost_reply
    with pytest.raises(ClientError):
        workspace.commit(client)
    client.put_object = original_put
    key = workspace.commit(client)
    assert key.endswith(snapshot_id + ".json")
    assert read_manifest(client, BUCKETS[2], YEAR, snapshot_id).entries == workspace.plan().entries
    assert len([name for _, name in client.objects if name.startswith(manifest_prefix(YEAR))]) == 1


def test_export_locks_relations_and_rejects_unrebuilt_staging():
    connection = Mock()
    connection.scalar.side_effect = [False, True]
    with pytest.raises(WarehouseBuildPending, match="fact_tourism_arrivals"):
        guard_warehouse_export(connection)
    statements = [call.args[0] for call in connection.exec_driver_sql.call_args_list]
    assert statements[0].startswith("SET LOCAL lock_timeout")
    assert statements[1].endswith("IN ACCESS SHARE MODE")
    assert all(relation.dataset in statements[1] for relation in RELATIONS)
    assert connection.scalar.call_count == 2
