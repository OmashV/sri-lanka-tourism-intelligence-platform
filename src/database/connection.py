"""Load local PostgreSQL settings and share a SQLAlchemy connection pool."""

import os
from functools import cache
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Engine

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def database_url() -> URL:
    """Build the Psycopg URL using process environment overrides over the root .env."""
    settings = {**dotenv_values(ENV_FILE, interpolate=False), **os.environ}
    password = settings.get("POSTGRES_PASSWORD")
    if not password:
        raise ValueError("Set POSTGRES_PASSWORD in the project .env or process environment.")

    port_text = settings.get("DB_PORT") or "5434"
    try:
        port = int(port_text)
    except ValueError:
        raise ValueError("DB_PORT must be an integer from 1 to 65535.") from None
    if not 1 <= port <= 65535:
        raise ValueError("DB_PORT must be an integer from 1 to 65535.")

    return URL.create(
        "postgresql+psycopg",
        username=settings.get("POSTGRES_USER") or "tourism_app",
        password=password,
        host=settings.get("DB_HOST") or "127.0.0.1",
        port=port,
        database=settings.get("POSTGRES_DB") or "tourism_dw",
    )


@cache
def get_engine() -> Engine:
    """Create a reusable pool that opens connections on demand."""
    return create_engine(
        database_url(),
        pool_size=5,
        max_overflow=5,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )
