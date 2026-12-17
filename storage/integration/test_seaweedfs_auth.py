"""Exercise SeaweedFS authentication inside the disposable test container pair."""

import os
import unittest
from contextlib import closing
from dataclasses import replace
from hashlib import sha256

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

from src.storage.check_connection import PAYLOAD, SMOKE_PREFIX, check_connection
from src.storage.config import StorageConfig
from src.storage.init_buckets import init_buckets
from src.storage.s3_client import create_s3_client


@unittest.skipUnless(
    os.environ.get("TOURISM_DISPOSABLE_SEAWEEDFS") == "1", "Run through storage/integration/compose.yaml"
)
class TestSeaweedFSAuthentication(unittest.TestCase):
    def setUp(self):
        self.settings = StorageConfig(
            "local",
            endpoint_url="http://127.0.0.1:8333",
            region="us-east-1",
            access_key=os.environ["LOCAL_S3_ACCESS_KEY"],
            secret_key=os.environ["LOCAL_S3_SECRET_KEY"],
        )

    def assert_list_denied(self, client):
        with self.assertRaises(ClientError) as error:
            client.list_buckets()
        self.assertEqual(error.exception.response["ResponseMetadata"]["HTTPStatusCode"], 403)

    def test_unsigned_request_is_denied(self):
        config = Config(signature_version=UNSIGNED, proxies={}, connect_timeout=5, read_timeout=5)
        with closing(
            boto3.client(
                "s3", endpoint_url=self.settings.endpoint_url, region_name=self.settings.region, config=config
            )
        ) as client:
            self.assert_list_denied(client)

    def test_wrong_access_key_or_secret_is_denied(self):
        for credential in ({"access_key": "unknown-test-key"}, {"secret_key": "wrong-test-secret"}):
            with self.subTest(credential=next(iter(credential))):
                with closing(create_s3_client(replace(self.settings, **credential))) as client:
                    self.assert_list_denied(client)

    def test_valid_credentials_create_a_bucket_and_round_trip_an_object(self):
        bucket = "tourism-test-auth"
        with closing(create_s3_client(self.settings)) as client:
            self.assertEqual(init_buckets(client, [bucket]), [bucket])
            self.assertEqual(init_buckets(client, [bucket]), [])
            self.assertEqual(check_connection(client, bucket), sha256(PAYLOAD).hexdigest())
            response = client.list_objects_v2(Bucket=bucket, Prefix=SMOKE_PREFIX)
            self.assertEqual(response["KeyCount"], 0)
