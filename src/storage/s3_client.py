"""Build an S3 client with separate local and AWS connection settings."""

import boto3
from botocore.client import BaseClient
from botocore.config import Config

from .config import StorageConfig, load_config


def create_s3_client(settings: StorageConfig | None = None) -> BaseClient:
    settings = load_config() if settings is None else settings
    if settings.backend == "aws":
        return boto3.client(
            "s3",
            region_name=settings.region,
            use_ssl=True,
            config=Config(ignore_configured_endpoint_urls=True),
        )

    return boto3.client(
        "s3",
        endpoint_url=settings.endpoint_url,
        region_name=settings.region or "us-east-1",
        aws_access_key_id=settings.access_key,
        aws_secret_access_key=settings.secret_key,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            proxies={},
            connect_timeout=5,
            read_timeout=10,
            retries={"mode": "standard", "total_max_attempts": 3},
        ),
    )
