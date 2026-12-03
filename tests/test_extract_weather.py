"""Unit tests for weather ingestion with mocked HTTP calls."""

import json
import logging
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import pytest
import requests
from urllib3.exceptions import MaxRetryError
from urllib3.response import HTTPResponse

from src.ingestion import extract_weather as weather


def api_response(body: bytes, status: int = 200) -> requests.Response:
    """Build a response with real Requests JSON parsing and status handling."""
    response = requests.Response()
    response.status_code = status
    response.url = weather.API_URL
    response.encoding = "utf-8"
    response._content = body
    return response


def daily_body(day: str, max_temperature: float | None = 31.0) -> bytes:
    """Build a one-day JSON body with extra metadata and preserved formatting."""
    payload = {
        "daily": {
            "time": [day],
            "temperature_2m_max": [max_temperature],
            "temperature_2m_min": [23.0],
            "precipitation_sum": [0.0],
        },
        "daily_units": {"temperature_2m_max": "°C"},
        "extra_metadata": "retained",
    }
    return (" " + json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


@pytest.fixture
def workspace_tmp_path(pytestconfig: pytest.Config) -> Iterator[Path]:
    """Give each file-based test its own writable directory inside the project."""
    with TemporaryDirectory(prefix=".pytest-tmp-", dir=pytestconfig.rootpath) as directory:
        yield Path(directory)


@pytest.fixture
def mocked_pipeline(
    workspace_tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Mock, Path]:
    """Point the CLI at temporary paths and replace its network session."""
    config = workspace_tmp_path / "locations.json"
    config.write_text(json.dumps([
        {"name": "colombo", "latitude": 6.9271, "longitude": 79.8612},
        {"name": "kandy", "latitude": 7.2906, "longitude": 80.6337},
    ]), encoding="utf-8")
    output_dir = workspace_tmp_path / "weather"
    session = Mock(spec=requests.Session)
    monkeypatch.setattr(weather, "LOCATIONS_FILE", config)
    monkeypatch.setattr(weather, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(weather, "create_session", lambda: nullcontext(session))
    return session, output_dir


def test_monthly_ranges_with_year_boundary_and_leap_day():
    assert list(weather.monthly_ranges(date(2023, 12, 30), date(2024, 3, 2))) == [
        (date(2023, 12, 30), date(2023, 12, 31)),
        (date(2024, 1, 1), date(2024, 1, 31)),
        (date(2024, 2, 1), date(2024, 2, 29)),
        (date(2024, 3, 1), date(2024, 3, 2)),
    ]


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_retry_statuses_stop_after_three_retries(status: int):
    with weather.create_session() as session:
        retry = session.get_adapter(weather.API_URL).max_retries
        response = HTTPResponse(status=status)
        for delay in (0, 2, 4):
            assert retry.is_retry("GET", status)
            retry = retry.increment(method="GET", url=weather.API_URL, response=response)
            assert retry.get_backoff_time() == delay
        with pytest.raises(MaxRetryError):
            retry.increment(method="GET", url=weather.API_URL, response=response)
        assert not retry.is_retry("GET", 404)
        assert not retry.is_retry("GET", 413, has_retry_after=True)
        assert not retry.is_retry("POST", status)


@pytest.mark.parametrize(("daily", "error"), [
    (None, "response is missing the daily object"),
    ({}, "daily.time must be an array"),
    ({"time": ["2025-01-01"]}, "daily.time has 1 records, expected 2"),
    ({"time": ["2025-01-01", "2025-01-03"]}, "daily.time must cover the requested range"),
    ({"time": ["2025-01-01", "2025-01-01"]}, "daily.time must cover the requested range"),
    ({"time": ["2025-01-02", "2025-01-01"]}, "daily.time must cover the requested range"),
    ({"time": ["2025-01-01", "2025-01-02"]}, "daily.temperature_2m_max must be an array"),
    (
        {"time": ["2025-01-01", "2025-01-02"], "temperature_2m_max": [30.0]},
        "daily.temperature_2m_max has 1 values, expected 2",
    ),
    (
        {"time": ["2025-01-01", "2025-01-02"], "temperature_2m_max": [30.0, "N/A"]},
        "non-numeric measurement on 2025-01-02",
    ),
])
def test_rejects_invalid_daily_arrays(daily: object, error: str):
    payload = {} if daily is None else {"daily": daily}
    with pytest.raises(ValueError, match=error):
        weather.validate_weather(payload, date(2025, 1, 1), date(2025, 1, 2))


@pytest.mark.parametrize("config", [
    [],
    [{"name": "../outside", "latitude": 6, "longitude": 79}],
    [{"name": "colombo", "latitude": True, "longitude": 79}],
    [{"name": "colombo", "latitude": 6, "longitude": 181}],
    [{"name": "colombo", "latitude": 6, "longitude": 79}] * 2,
])
def test_rejects_invalid_location_config(config: list, workspace_tmp_path: Path):
    path = workspace_tmp_path / "locations.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError):
        weather.load_locations(path)


@pytest.mark.parametrize("args", [
    ["--start-date", "20250101"],
    ["--end-date", "2025-02-29"],
    ["--start-date", "2025-02-01", "--end-date", "2025-01-01"],
])
def test_invalid_cli_args_exit_with_usage_error(args: list[str]):
    with pytest.raises(SystemExit) as exc:
        weather.main(args)
    assert exc.value.code == 2


def test_cli_preserves_raw_bytes_and_overwrites_same_partition(
    mocked_pipeline: tuple[Mock, Path], caplog: pytest.LogCaptureFixture
):
    session, output_dir = mocked_pipeline
    day = "2025-01-15"
    body = daily_body(day, max_temperature=None)
    session.get.return_value = api_response(body)
    args = ["--start-date", day, "--end-date", day]

    with caplog.at_level(logging.INFO, logger=weather.LOGGER.name):
        assert weather.main(args) == 0

    assert session.get.call_count == 2
    session.get.assert_any_call(weather.API_URL, params={
        "latitude": 6.9271,
        "longitude": 79.8612,
        "start_date": day,
        "end_date": day,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
        "timezone": "Asia/Colombo",
    }, timeout=30)
    partitions = [
        output_dir / f"location={name}" / "year=2025" / "month=01" / "weather.json"
        for name in ("colombo", "kandy")
    ]
    assert all(path.read_bytes() == body for path in partitions)

    events = [json.loads(record.getMessage()) for record in caplog.records]
    warnings = [event for event in events if event["event"] == "missing_measurements"]
    assert {event["location"] for event in warnings} == {"colombo", "kandy"}
    assert all(event["dates"] == [day] and event["count"] == 1 for event in warnings)
    assert all(event["measurement"] == "temperature_2m_max" for event in warnings)
    saved = [event for event in events if event["event"] == "partition_saved"]
    assert {event["path"] for event in saved} == {str(path) for path in partitions}
    assert all(event["records"] == 1 for event in saved)

    refreshed = daily_body(day, max_temperature=32.0)
    session.get.return_value = api_response(refreshed)
    assert weather.main(args) == 0
    assert set(path for path in output_dir.rglob("*") if path.is_file()) == set(partitions)
    assert all(path.read_bytes() == refreshed for path in partitions)


def test_cli_keeps_processing_after_http_and_json_failures(
    mocked_pipeline: tuple[Mock, Path], caplog: pytest.LogCaptureFixture
):
    session, output_dir = mocked_pipeline
    jan_body = daily_body("2025-01-01")
    session.get.side_effect = [
        api_response(b"{}", status=503),
        api_response(jan_body),
        api_response(b"not JSON"),
        api_response(jan_body),
    ]
    old_path = output_dir / "location=colombo" / "year=2024" / "month=12" / "weather.json"
    old_path.parent.mkdir(parents=True)
    old_body = daily_body("2024-12-31")
    old_path.write_bytes(old_body)

    assert weather.main(["--start-date", "2024-12-31", "--end-date", "2025-01-01"]) == 1
    assert session.get.call_count == 4
    assert old_path.read_bytes() == old_body
    assert not (output_dir / "location=kandy" / "year=2024").exists()
    for name in ("colombo", "kandy"):
        path = output_dir / f"location={name}" / "year=2025" / "month=01" / "weather.json"
        assert path.read_bytes() == jan_body

    events = [json.loads(record.getMessage()) for record in caplog.records]
    failures = [event for event in events if event["event"] == "partition_failed"]
    assert [(event["location"], event["error_type"]) for event in failures] == [
        ("colombo", "HTTPError"),
        ("kandy", "JSONDecodeError"),
    ]
    assert all(event["start_date"] == "2024-12-31" for event in failures)


def test_failed_atomic_replace_preserves_previous_file(workspace_tmp_path: Path):
    destination = workspace_tmp_path / "weather.json"
    destination.write_bytes(b"previous data")

    with patch.object(Path, "replace", side_effect=PermissionError("destination locked")):
        with pytest.raises(PermissionError, match="destination locked"):
            weather.save_raw_data(b"new data", destination)

    assert destination.read_bytes() == b"previous data"
    assert list(workspace_tmp_path.iterdir()) == [destination]
