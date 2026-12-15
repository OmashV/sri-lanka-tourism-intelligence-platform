"""Describe immutable objects and publish one commit record per lake snapshot."""

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from uuid import uuid4

from botocore.client import BaseClient
from botocore.exceptions import ClientError

MANIFEST_LIMIT = 1024 * 1024
SNAPSHOT_ID = re.compile(r"[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}")
SHA256 = re.compile(r"[0-9a-f]{64}")
FORMATS = {
    "pdf": "application/pdf",
    "csv": "text/csv",
    "json": "application/json",
    "parquet": "application/vnd.apache.parquet",
}


def object_key(*parts: str) -> str:
    """Use portable, relative S3 keys and reject traversal and ambiguous segments."""
    segments = "/".join(parts).replace("\\", "/").split("/")
    if not all(
        segment not in {".", ".."} and re.fullmatch(r"[A-Za-z0-9_.=-]+", segment) for segment in segments
    ):
        raise ValueError("Object keys require safe relative path segments.")
    key = "/".join(segments)
    if len(key) > 1024:
        raise ValueError("Object key exceeds the S3 length limit.")
    return key


@dataclass(frozen=True)
class Entry:
    dataset: str
    bucket: str
    path: str
    key: str
    sha256: str
    size: int
    rows: int | None
    format: str
    lineage: str
    synthetic: bool

    def __post_init__(self) -> None:
        if self.format not in FORMATS or not SHA256.fullmatch(self.sha256):
            raise ValueError("Manifest entry has an invalid format or SHA-256.")
        if type(self.size) is not int or self.size <= 0:
            raise ValueError("Manifest entry must have a positive byte length.")
        if self.rows is not None and (type(self.rows) is not int or self.rows < 0):
            raise ValueError("Manifest row count must be a nonnegative integer.")
        if self.format in {"csv", "parquet"} and self.rows is None:
            raise ValueError("Tabular manifest entry is missing a row count.")
        if self.path != object_key(self.path) or self.key != content_key(
            self.dataset, self.path, self.sha256
        ):
            raise ValueError("Manifest entry does not use a canonical content key.")
        if not isinstance(self.lineage, str) or not self.lineage or type(self.synthetic) is not bool:
            raise ValueError("Manifest entry is missing lineage or synthetic designation.")


def content_key(dataset: str, path: str, sha256: str) -> str:
    return object_key("objects", f"sha256={sha256}", dataset, path)


def manifest_prefix(year: int) -> str:
    return f"snapshots/year={year:04d}/"


def manifest_key(year: int, snapshot_id: str) -> str:
    if not SNAPSHOT_ID.fullmatch(snapshot_id):
        raise ValueError("Invalid snapshot identifier.")
    return manifest_prefix(year) + snapshot_id + ".json"


def new_snapshot_id(timestamp: datetime | None = None) -> str:
    timestamp = timestamp or datetime.now(timezone.utc)
    return timestamp.strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid4().hex


@dataclass(frozen=True)
class Manifest:
    year: int
    snapshot_id: str
    published_at: str
    locations: tuple[str, ...]
    schemas: dict
    metrics: dict
    entries: tuple[Entry, ...]

    def __post_init__(self) -> None:
        timestamp = datetime.fromisoformat(self.published_at)
        if (
            type(self.year) is not int
            or not 1000 <= self.year <= 9998
            or timestamp.utcoffset() != timezone.utc.utcoffset(None)
        ):
            raise ValueError("Manifest year, timestamp or identifier is invalid.")
        manifest_key(self.year, self.snapshot_id)
        datetime.strptime(self.snapshot_id.split("-", 1)[0], "%Y%m%dT%H%M%S%fZ")
        if (
            not self.locations
            or self.locations != tuple(sorted(set(self.locations)))
            or any(not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", item) for item in self.locations)
        ):
            raise ValueError("Manifest must identify a unique set of configured locations.")
        unique = {(item.dataset, item.path) for item in self.entries}
        if (
            not unique
            or len(unique) != len(self.entries)
            or set(self.schemas) != {dataset for dataset, _ in unique}
        ):
            raise ValueError("Manifest entries or schema inventory are incomplete or duplicated.")

    @classmethod
    def create(
        cls,
        year: int,
        locations: tuple[str, ...],
        schemas: dict,
        metrics: dict,
        entries: list[Entry],
        *,
        snapshot_id: str | None = None,
    ):
        timestamp = datetime.now(timezone.utc)
        snapshot_id = snapshot_id or new_snapshot_id(timestamp)
        return cls(
            year,
            snapshot_id,
            timestamp.isoformat(),
            locations,
            schemas,
            metrics,
            tuple(sorted(entries, key=lambda item: (item.dataset, item.path))),
        )

    def encode(self) -> bytes:
        data = json.dumps(
            {"version": 1, **asdict(self)},
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        if len(data) > MANIFEST_LIMIT:
            raise ValueError("Snapshot manifest exceeds the size limit.")
        return data

    @classmethod
    def decode(cls, payload: bytes) -> "Manifest":
        if len(payload) > MANIFEST_LIMIT:
            raise ValueError("Snapshot manifest exceeds the size limit.")
        try:
            document = json.loads(payload)
            if document.pop("version") != 1:
                raise ValueError("Unsupported manifest version.")
            document["locations"] = tuple(document["locations"])
            document["entries"] = tuple(Entry(**item) for item in document["entries"])
            return cls(**document)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError("Invalid snapshot manifest.") from error


def commit_manifest(client: BaseClient, gold_bucket: str, manifest: Manifest) -> str:
    key = manifest_key(manifest.year, manifest.snapshot_id)
    try:
        client.put_object(
            Bucket=gold_bucket, Key=key, Body=manifest.encode(), ContentType=FORMATS["json"], IfNoneMatch="*"
        )
    except ClientError as error:
        # An earlier attempt can have committed before its response was lost.
        if error.response["Error"]["Code"] not in {"412", "PreconditionFailed"}:
            raise
        if read_manifest(client, gold_bucket, manifest.year, manifest.snapshot_id) != manifest:
            raise ValueError("A different manifest already occupies this snapshot key.") from None
    return key


def read_manifest(client: BaseClient, gold_bucket: str, year: int, snapshot_id: str | None) -> Manifest:
    if snapshot_id is None:
        prefix = manifest_prefix(year)
        paginator = client.get_paginator("list_objects_v2")
        objects = (
            item
            for page in paginator.paginate(Bucket=gold_bucket, Prefix=prefix)
            for item in page.get("Contents", ())
        )
        latest = max(
            (
                item
                for item in objects
                if item["Key"].endswith(".json") and SNAPSHOT_ID.fullmatch(item["Key"][len(prefix) : -5])
            ),
            key=lambda item: (item["LastModified"], item["Key"]),
            default=None,
        )
        if latest is None:
            raise ValueError(f"No completed snapshot for {year}.")
        snapshot_id = latest["Key"][len(prefix) : -5]
    key = manifest_key(year, snapshot_id)
    with client.get_object(Bucket=gold_bucket, Key=key)["Body"] as body:
        manifest = Manifest.decode(body.read(MANIFEST_LIMIT + 1))
    if (manifest.year, manifest.snapshot_id) != (year, snapshot_id):
        raise ValueError("Manifest identity does not agree with its key.")
    return manifest
