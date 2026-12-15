"""Create the local bronze, silver and gold buckets if needed."""

from collections.abc import Iterable
from contextlib import closing

from botocore.client import BaseClient
from botocore.exceptions import ClientError

from .config import load_config
from .s3_client import create_s3_client


def init_buckets(client: BaseClient, buckets: Iterable[str]) -> list[str]:
    """Return the buckets created by this call, preserving existing buckets."""
    created = []
    for name in buckets:
        try:
            client.head_bucket(Bucket=name)
            continue
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in {"404", "NotFound", "NoSuchBucket"}:
                raise
        try:
            client.create_bucket(Bucket=name)
            created.append(name)
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                raise
            # Another initializer may have created it between HEAD and CREATE.
            client.head_bucket(Bucket=name)
    return created


def main() -> None:
    settings = load_config()
    settings.require_local()
    with closing(create_s3_client(settings)) as client:
        created = init_buckets(client, settings.buckets)
    for bucket in settings.buckets:
        print(f"{bucket}: {'created' if bucket in created else 'already available'}")


if __name__ == "__main__":
    main()
