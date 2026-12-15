from contextlib import closing
from hashlib import sha256
from io import BytesIO
from unittest.mock import Mock
from uuid import UUID

import boto3
import pytest
from botocore.awsrequest import AWSResponse
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from botocore.stub import Stubber

from src.storage import check_connection, init_buckets, s3_client
from src.storage.config import load_config

LOCAL = {
    "S3_ENDPOINT_URL": "http://127.0.0.1:8333",
    "LOCAL_S3_ACCESS_KEY": "fixture-access-key",
    "LOCAL_S3_SECRET_KEY": "fixture-secret-key",
}
BUCKET = "tourism-bronze"


@pytest.fixture
def stubbed_s3():
    with (
        closing(
            boto3.client(
                "s3",
                endpoint_url=LOCAL["S3_ENDPOINT_URL"],
                region_name="us-east-1",
                aws_access_key_id=LOCAL["LOCAL_S3_ACCESS_KEY"],
                aws_secret_access_key=LOCAL["LOCAL_S3_SECRET_KEY"],
            )
        ) as client,
        Stubber(client) as stub,
    ):
        yield client, stub
        stub.assert_no_pending_responses()


@pytest.mark.parametrize(
    "endpoint",
    [
        None,
        "https://s3.amazonaws.com",
        "http://127.0.0.2:8333",
        "http://seaweedfs:80",
        "http://localhost:8333/path",
        "http://localhost:8333@external.invalid",
        "http://localhost:8333?x=1",
    ],
)
def test_local_config_requires_approved_endpoint(tmp_path, endpoint):
    environ = {k: v for k, v in LOCAL.items() if k != "S3_ENDPOINT_URL"}
    if endpoint is not None:
        environ["S3_ENDPOINT_URL"] = endpoint
    with pytest.raises(ValueError, match="S3_ENDPOINT_URL"):
        load_config(environ=environ, env_file=tmp_path / "absent")


@pytest.mark.parametrize("missing", ["LOCAL_S3_ACCESS_KEY", "LOCAL_S3_SECRET_KEY"])
def test_local_client_does_not_fall_back_to_aws_credentials(tmp_path, missing):
    environ = {k: v for k, v in LOCAL.items() if k != missing}
    environ.update(AWS_ACCESS_KEY_ID="aws-fixture", AWS_SECRET_ACCESS_KEY="aws-fixture-secret")
    with pytest.raises(ValueError, match="LOCAL_S3"):
        load_config(environ=environ, env_file=tmp_path / "absent")


def test_local_client_uses_dotenv_and_path_style(monkeypatch, tmp_path):
    env_file = tmp_path / ".env.storage"
    env_file.write_text("\n".join(f"{key}={value}" for key, value in LOCAL.items()), encoding="utf-8")
    settings = load_config(environ={"S3_ENDPOINT_URL": "http://seaweedfs:8333"}, env_file=env_file)
    client = Mock()
    monkeypatch.setattr(s3_client.boto3, "client", client)
    s3_client.create_s3_client(settings)
    args = client.call_args.kwargs
    assert args["endpoint_url"] == "http://seaweedfs:8333"
    assert args["aws_access_key_id"] == LOCAL["LOCAL_S3_ACCESS_KEY"]
    assert args["aws_secret_access_key"] == LOCAL["LOCAL_S3_SECRET_KEY"]
    assert args["config"].s3 == {"addressing_style": "path"}
    assert args["config"].proxies == {}
    assert LOCAL["LOCAL_S3_SECRET_KEY"] not in repr(settings)


def test_aws_mode_skips_dotenv_and_uses_native_resolution(monkeypatch):
    client = Mock()
    read_dotenv = Mock(side_effect=AssertionError("Explicit AWS mode read the local settings file"))
    monkeypatch.setattr(s3_client.boto3, "client", client)
    monkeypatch.setattr("src.storage.config.dotenv_values", read_dotenv)
    settings = load_config(environ={**LOCAL, "S3_ENDPOINT_URL": "", "S3_BACKEND": "aws"})
    s3_client.create_s3_client(settings)
    args = client.call_args.kwargs
    assert set(args) == {"region_name", "use_ssl", "config"}
    assert args["use_ssl"] is True
    assert args["config"].ignore_configured_endpoint_urls is True
    assert settings.access_key is settings.secret_key is None
    with pytest.raises(ValueError, match="Unset S3_ENDPOINT_URL"):
        load_config(environ={**LOCAL, "S3_BACKEND": "aws"})
    read_dotenv.assert_not_called()


@pytest.mark.parametrize("backend", ["local", "aws"])
def test_s3_signs_for_the_selected_endpoint_and_credential_chain(monkeypatch, tmp_path, backend):
    monkeypatch.setattr(s3_client.boto3, "DEFAULT_SESSION", None)
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SECURITY_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "AWS_ACCESS_KEY_ID": "aws-fixture-key",
        "AWS_SECRET_ACCESS_KEY": "aws-fixture-secret",
        "AWS_SESSION_TOKEN": "aws-fixture-token",
        "AWS_CONFIG_FILE": str(tmp_path / "aws-config"),
        "AWS_SHARED_CREDENTIALS_FILE": str(tmp_path / "aws-credentials"),
        "AWS_ENDPOINT_URL_S3": "https://unexpected.invalid",
        "AWS_EC2_METADATA_DISABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    environ = {**LOCAL, "S3_REGION": "us-west-2"}
    if backend == "aws":
        environ.update(S3_BACKEND="aws", S3_ENDPOINT_URL="")
    settings = load_config(environ=environ, env_file=tmp_path / "absent")

    def receive(request, **kwargs):
        if backend == "local":
            assert request.url == "http://127.0.0.1:8333/"
            key = LOCAL["LOCAL_S3_ACCESS_KEY"]
            assert "X-Amz-Security-Token" not in request.headers
        else:
            assert request.url == "https://s3.us-west-2.amazonaws.com/"
            key = "aws-fixture-key"
            assert request.headers["X-Amz-Security-Token"] == b"aws-fixture-token"
        authorization = request.headers["Authorization"].decode("ascii")
        assert authorization.startswith(f"AWS4-HMAC-SHA256 Credential={key}/")
        assert "/us-west-2/s3/aws4_request," in authorization
        raw = Mock(stream=lambda: iter([b"<ListAllMyBucketsResult><Buckets/></ListAllMyBucketsResult>"]))
        return AWSResponse(request.url, 200, {}, raw)

    transport = Mock(side_effect=receive)
    monkeypatch.setattr("botocore.httpsession.URLLib3Session.send", transport)
    with closing(s3_client.create_s3_client(settings)) as client:
        assert client.list_buckets()["Buckets"] == []
        if backend == "local":
            assert (client.meta.config.connect_timeout, client.meta.config.read_timeout) == (5, 10)
            assert client.meta.config.retries == {"mode": "standard", "total_max_attempts": 3}
    transport.assert_called_once()


@pytest.mark.parametrize("module", [init_buckets, check_connection])
def test_commands_reject_aws_before_constructing_a_client(monkeypatch, module):
    monkeypatch.setattr(module, "load_config", lambda: load_config(environ={"S3_BACKEND": "aws"}))
    create_client = Mock()
    monkeypatch.setattr(module, "create_s3_client", create_client)
    with pytest.raises(ValueError, match="requires S3_BACKEND=local"):
        module.main()
    create_client.assert_not_called()


def test_bucket_initialization_is_idempotent(stubbed_s3):
    client, stub = stubbed_s3
    buckets = (BUCKET, "tourism-silver", "tourism-gold")
    stub.add_response("head_bucket", {}, {"Bucket": BUCKET})
    for name in buckets[1:]:
        stub.add_client_error(
            "head_bucket", service_error_code="404", http_status_code=404, expected_params={"Bucket": name}
        )
        stub.add_response("create_bucket", {}, {"Bucket": name})
    assert init_buckets.init_buckets(client, buckets) == list(buckets[1:])
    for name in buckets:
        stub.add_response("head_bucket", {}, {"Bucket": name})
    assert init_buckets.init_buckets(client, buckets) == []


def test_bucket_initialization_handles_concurrent_creation(stubbed_s3):
    client, stub = stubbed_s3
    stub.add_client_error("head_bucket", service_error_code="404", http_status_code=404)
    stub.add_client_error("create_bucket", service_error_code="BucketAlreadyOwnedByYou", http_status_code=409)
    stub.add_response("head_bucket", {}, {"Bucket": BUCKET})
    assert init_buckets.init_buckets(client, [BUCKET]) == []


def test_bucket_initialization_never_creates_on_access_denied(stubbed_s3):
    client, stub = stubbed_s3
    stub.add_client_error("head_bucket", service_error_code="403", http_status_code=403)
    with pytest.raises(ClientError, match="403"):
        init_buckets.init_buckets(client, [BUCKET])


@pytest.mark.parametrize(
    "payload,version",
    [
        (check_connection.PAYLOAD, None),
        (check_connection.PAYLOAD, "null"),
        (b"wrong checksum", "new-version"),
    ],
)
def test_smoke_only_cleans_up_its_object(monkeypatch, stubbed_s3, payload, version):
    client, stub = stubbed_s3
    identifier = UUID(int=1)
    monkeypatch.setattr(check_connection, "uuid4", lambda: identifier)
    address = {"Bucket": BUCKET, "Key": f"{check_connection.SMOKE_PREFIX}{identifier.hex}.txt"}
    etag = '"smoke-etag"'
    stub.add_response("list_buckets", {}, {})
    put = {**address, "Body": check_connection.PAYLOAD, "ContentType": "text/plain", "IfNoneMatch": "*"}
    target = {**address, "IfMatch": etag}
    uploaded = {"ETag": etag}
    if version:
        uploaded["VersionId"] = version
        target["VersionId"] = version
    stub.add_response("put_object", uploaded, put)
    raw = BytesIO(payload)
    stub.add_response("get_object", {"Body": StreamingBody(raw, len(payload))}, target)
    stub.add_response("delete_object", {}, target)
    if payload == check_connection.PAYLOAD:
        assert check_connection.check_connection(client, BUCKET) == sha256(payload).hexdigest()
    else:
        with pytest.raises(RuntimeError, match="SHA-256"):
            check_connection.check_connection(client, BUCKET)
    assert raw.closed


def test_smoke_never_deletes_when_the_upload_is_rejected(stubbed_s3):
    client, stub = stubbed_s3
    stub.add_response("list_buckets", {}, {})
    stub.add_client_error("put_object", service_error_code="PreconditionFailed", http_status_code=412)
    with pytest.raises(ClientError, match="PreconditionFailed"):
        check_connection.check_connection(client, BUCKET)
