"""Load isolated SeaweedFS settings or explicitly select AWS S3."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[2] / ".env.storage"
LOCAL_ENDPOINTS = frozenset({"http://127.0.0.1:8333", "http://localhost:8333", "http://seaweedfs:8333"})
DEFAULT_BUCKETS = ("tourism-bronze", "tourism-silver", "tourism-gold")


@dataclass(frozen=True)
class StorageConfig:
    backend: str
    endpoint_url: str | None = None
    region: str | None = None
    access_key: str | None = field(default=None, repr=False)
    secret_key: str | None = field(default=None, repr=False)
    buckets: tuple[str, str, str] = DEFAULT_BUCKETS

    def __post_init__(self) -> None:
        if self.backend == "aws":
            if any(value is not None for value in (self.endpoint_url, self.access_key, self.secret_key)):
                raise ValueError("AWS mode uses native endpoints and the AWS credential provider chain.")
            return
        if self.backend != "local":
            raise ValueError("S3_BACKEND must be local or aws.")
        if self.endpoint_url not in LOCAL_ENDPOINTS:
            raise ValueError("Set S3_ENDPOINT_URL to an approved local HTTP endpoint on port 8333.")
        if not all(
            value and not any(c.isspace() for c in value) for value in (self.access_key, self.secret_key)
        ):
            raise ValueError("Set LOCAL_S3_ACCESS_KEY and LOCAL_S3_SECRET_KEY.")
        if len(set(self.buckets)) != 3 or not all(
            isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", name)
            for name in self.buckets
        ):
            raise ValueError(
                "Set three distinct local bucket names using lowercase letters, numbers and hyphens."
            )

    def require_local(self) -> None:
        if self.backend != "local":
            raise ValueError("This command requires S3_BACKEND=local.")


def load_config(
    *,
    environ: Mapping[str, str] | None = None,
    env_file: Path = ENV_FILE,
) -> StorageConfig:
    process = os.environ if environ is None else environ
    # AWS mode never reads the local dotenv file. It must be selected explicitly.
    if process.get("S3_BACKEND") == "aws":
        if process.get("S3_ENDPOINT_URL"):
            raise ValueError("Unset S3_ENDPOINT_URL before selecting AWS mode.")
        return StorageConfig("aws", region=process.get("S3_REGION") or None)

    settings = {**dotenv_values(env_file, interpolate=False, encoding="utf-8-sig"), **process}
    if settings.get("S3_BACKEND", "local") != "local":
        raise ValueError(
            "Use local mode in .env.storage or explicitly set S3_BACKEND=aws in the process environment."
        )
    return StorageConfig(
        "local",
        endpoint_url=settings.get("S3_ENDPOINT_URL"),
        region=settings.get("S3_REGION") or "us-east-1",
        access_key=settings.get("LOCAL_S3_ACCESS_KEY"),
        secret_key=settings.get("LOCAL_S3_SECRET_KEY"),
        buckets=(
            settings.get("S3_BRONZE_BUCKET", DEFAULT_BUCKETS[0]),
            settings.get("S3_SILVER_BUCKET", DEFAULT_BUCKETS[1]),
            settings.get("S3_GOLD_BUCKET", DEFAULT_BUCKETS[2]),
        ),
    )
