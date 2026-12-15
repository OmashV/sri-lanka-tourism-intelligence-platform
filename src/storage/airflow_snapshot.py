"""Run one Airflow lake phase in the isolated storage environment."""

import argparse
import errno
import json
import logging
import os
import re
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError

from .config import load_config
from .export_parquet import WarehouseBuildPending
from .manifest import Manifest, commit_manifest, manifest_key, new_snapshot_id
from .publish_snapshot import prepare_snapshot, upload_objects
from .s3_client import create_s3_client
from .sync_files import LocalObject
from .verify_snapshot import reporting_year, validate_inventory, verify_objects

ROOT = Path("/opt/tourism/lake")
CREDENTIALS = Path("/run/secrets/tourism_storage_environment")
ENDPOINT = "http://seaweedfs:8333"
UPLOAD_PHASES = {"publish_bronze": 0, "publish_silver": 1, "publish_gold": 2}
PHASES = (
    "validate_configuration",
    "verify_source_snapshot",
    *UPLOAD_PHASES,
    "verify_objects",
    "publish_manifest",
)
LOGGER = logging.getLogger(__name__)


def keep_first(path: Path, contents: bytes) -> bytes:
    """Install a complete state record once, even when an attempt is interrupted."""
    with TemporaryDirectory(dir=path.parent) as directory:
        pending = Path(directory) / path.name
        pending.write_bytes(contents)
        try:
            os.link(pending, path)
        except FileExistsError:
            pass
    return path.read_bytes()


class RunWorkspace:
    def __init__(self, root: Path, run_key: str, year: int, buckets: tuple[str, str, str]):
        if not re.fullmatch(r"[0-9a-f]{64}", run_key):
            raise ValueError("Invalid Airflow workspace key.")
        self.root = root / run_key
        self.year = year
        self.buckets = buckets
        self.prepared = self.root / "prepared"

    def initialize(self) -> str:
        self.root.mkdir(mode=0o700, exist_ok=True)
        identity = {"year": self.year, "buckets": self.buckets, "snapshot_id": new_snapshot_id()}
        keep_first(self.root / "run.json", json.dumps(identity).encode())
        return self.snapshot_id()

    def snapshot_id(self) -> str:
        identity = json.loads((self.root / "run.json").read_bytes())
        if (identity["year"], tuple(identity["buckets"])) != (self.year, self.buckets):
            raise ValueError("The reporting year or buckets changed for this Airflow run.")
        snapshot_id = identity["snapshot_id"]
        manifest_key(self.year, snapshot_id)
        return snapshot_id

    def plan(self) -> Manifest:
        plan = Manifest.decode((self.prepared / "plan.json").read_bytes())
        if (plan.year, plan.snapshot_id) != (self.year, self.snapshot_id()):
            raise ValueError("The prepared export belongs to a different Airflow run.")
        validate_inventory(self.year, plan.locations, plan.entries, self.buckets)
        return plan

    def prepare(self) -> Manifest:
        snapshot_id = self.snapshot_id()
        if not self.prepared.exists():
            with TemporaryDirectory(dir=self.root) as directory:
                pending = Path(directory) / "prepared"
                pending.mkdir()
                objects, schemas, locations, metrics = prepare_snapshot(self.year, pending, self.buckets)
                plan = Manifest.create(
                    self.year,
                    locations,
                    schemas,
                    metrics,
                    [item.entry for item in objects],
                    snapshot_id=snapshot_id,
                )
                (pending / "plan.json").write_bytes(plan.encode())
                try:
                    pending.rename(self.prepared)
                except OSError as error:
                    if error.errno not in {errno.EEXIST, errno.ENOTEMPTY}:
                        raise
        return self.plan()

    def upload(self, client, tier: int) -> int:
        plan = self.plan()
        objects = [
            LocalObject(self.prepared / entry.dataset / entry.path, entry)
            for entry in plan.entries
            if entry.bucket == self.buckets[tier]
        ]
        return upload_objects(client, objects)

    def verify(self, client) -> None:
        plan = self.plan()
        verify_objects(client, plan.entries, plan.schemas, plan.metrics)
        digest = sha256(plan.encode()).hexdigest().encode("ascii")
        if keep_first(self.root / "verified.sha256", digest) != digest:
            raise ValueError("Verification evidence belongs to a different export.")

    def commit(self, client) -> str:
        plan = self.plan()
        marker = self.root / "verified.sha256"
        digest = sha256(plan.encode()).hexdigest().encode("ascii")
        if not marker.is_file() or marker.read_bytes() != digest:
            raise ValueError("The prepared export has not passed object verification.")
        candidate = replace(plan, published_at=datetime.now(timezone.utc).isoformat())
        manifest = Manifest.decode(keep_first(self.root / "commit.json", candidate.encode()))
        if replace(manifest, published_at=plan.published_at) != plan:
            raise ValueError("The saved manifest differs from the verified export.")
        return commit_manifest(client, self.buckets[2], manifest)


def storage_settings():
    if os.environ.get("S3_BACKEND") != "local" or os.environ.get("S3_ENDPOINT_URL") != ENDPOINT:
        raise ValueError("Apply the storage Airflow Compose override for the local SeaweedFS endpoint.")
    if (os.environ.get("DB_HOST"), os.environ.get("DB_PORT")) != ("postgres", "5432"):
        raise ValueError("The scheduler must use the internal PostgreSQL warehouse endpoint.")
    if not ROOT.is_dir() or not os.access(ROOT, os.W_OK) or not CREDENTIALS.is_file():
        raise ValueError("The scheduler needs the lake workspace volume and the storage credentials secret.")
    settings = load_config(env_file=CREDENTIALS)
    settings.require_local()
    return settings


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("--year", type=reporting_year, required=True)
    parser.add_argument("--run-key", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        settings = storage_settings()
        workspace = RunWorkspace(ROOT, args.run_key, args.year, settings.buckets)
        if args.phase == "verify_source_snapshot":
            plan = workspace.prepare()
            LOGGER.info("Prepared snapshot %s with %s objects.", plan.snapshot_id, len(plan.entries))
            return 0
        with closing(create_s3_client(settings)) as client:
            if args.phase == "validate_configuration":
                for bucket in settings.buckets:
                    client.head_bucket(Bucket=bucket)
                LOGGER.info("Local storage validated for snapshot %s.", workspace.initialize())
            elif args.phase in UPLOAD_PHASES:
                count = workspace.upload(client, UPLOAD_PHASES[args.phase])
                LOGGER.info("Uploaded %s new objects for %s.", count, workspace.snapshot_id())
            elif args.phase == "verify_objects":
                workspace.verify(client)
                LOGGER.info("Verified downloaded objects for %s.", workspace.snapshot_id())
            else:
                LOGGER.info("Committed %s.", workspace.commit(client))
    except WarehouseBuildPending as error:
        LOGGER.error("%s", error)
        return 1
    except SQLAlchemyError:
        LOGGER.error("Read-only warehouse export failed. Check database availability and schema permissions.")
        return 1
    except (ClientError, BotoCoreError) as error:
        LOGGER.error("Local S3 phase failed (%s).", type(error).__name__)
        return 1
    except (ValueError, OSError, pa.ArrowException) as error:
        LOGGER.error("Lake phase %s failed. %s", args.phase, error)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
