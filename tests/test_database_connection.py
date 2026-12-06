"""Verify PostgreSQL connection settings without opening a database connection."""

from pathlib import Path

import pytest

from src.database import connection


@pytest.mark.parametrize(
    ("file_port", "environment_port", "expected_port"),
    [(None, None, 5434), ("", None, 5434), ("5440", None, 5440), ("5440", "5441", 5441)],
)
def test_postgres_host_port(
    workspace_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    file_port: str | None,
    environment_port: str | None,
    expected_port: int,
) -> None:
    env_file = workspace_tmp_path / ".env"
    if file_port is not None:
        env_file.write_text(f"DB_PORT={file_port}\n", encoding="utf-8")
    monkeypatch.setattr(connection, "ENV_FILE", env_file)
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-only-password")
    monkeypatch.delenv("DB_HOST", raising=False)
    monkeypatch.delenv("DB_PORT", raising=False)
    if environment_port is not None:
        monkeypatch.setenv("DB_PORT", environment_port)

    url = connection.database_url()

    assert (url.host, url.port) == ("127.0.0.1", expected_port)


def test_postgres_env_example_matches_connection_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connection, "ENV_FILE", connection.ENV_FILE.with_name(".env.example"))
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-only-password")
    monkeypatch.delenv("DB_HOST", raising=False)
    monkeypatch.delenv("DB_PORT", raising=False)

    url = connection.database_url()

    assert (url.host, url.port) == ("127.0.0.1", 5434)
