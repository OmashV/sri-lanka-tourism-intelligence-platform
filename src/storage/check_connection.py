"""Verify the local S3 connection with a disposable test object."""

from contextlib import closing
from hashlib import sha256
from uuid import uuid4

from botocore.client import BaseClient

from .config import load_config
from .s3_client import create_s3_client

SMOKE_PREFIX = "_smoke-tests/day08/"
PAYLOAD = b"Sri Lanka Tourism Intelligence Platform Day 08 S3 smoke test\n"


def check_connection(client: BaseClient, bucket: str) -> str:
    """Check signed access and a round trip, then remove only the uploaded object."""
    client.list_buckets()
    key = f"{SMOKE_PREFIX}{uuid4().hex}.txt"
    uploaded = client.put_object(
        Bucket=bucket,
        Key=key,
        Body=PAYLOAD,
        ContentType="text/plain",
        IfNoneMatch="*",
    )
    etag = uploaded.get("ETag")
    if not etag:
        raise RuntimeError(f"Upload returned no ETag. Conditional cleanup skipped for {bucket}/{key}.")

    location = {"Bucket": bucket, "Key": key}
    version_id = uploaded.get("VersionId")
    if version_id:
        location["VersionId"] = version_id
    try:
        body = client.get_object(**location, IfMatch=etag)["Body"]
        try:
            downloaded = sha256(body.read(len(PAYLOAD) + 1)).hexdigest()
        finally:
            body.close()
        if downloaded != sha256(PAYLOAD).hexdigest():
            raise RuntimeError("The smoke-test download has a different SHA-256 checksum.")
    finally:
        client.delete_object(**location, IfMatch=etag)
    return downloaded


def main() -> None:
    settings = load_config()
    settings.require_local()
    bucket = settings.buckets[0]
    with closing(create_s3_client(settings)) as client:
        checksum = check_connection(client, bucket)
    print(f"Authenticated upload, download and cleanup succeeded in {bucket}. SHA-256: {checksum}")


if __name__ == "__main__":
    main()
