"""Apply versioned PostgreSQL schema migrations without rebuilding tables."""

import hashlib
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .connection import get_engine

MIGRATIONS = Path(__file__).resolve().parents[2] / "sql" / "migrations"


def initialize(engine: Engine, directory: Path = MIGRATIONS) -> list[str]:
    """Apply missing migrations in order and reject edited applied versions."""
    files = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    if not files or len({path.name[:3] for path in files}) != len(files):
        raise ValueError("Migration files are missing or use duplicate version numbers.")
    applied = []
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 714_250_040_001})
        conn.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS audit")
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS audit.schema_migrations (
                version text PRIMARY KEY,
                source_sha256 text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        known = dict(
            conn.execute(text("SELECT version, source_sha256 FROM audit.schema_migrations")).tuples().all()
        )
        if known.keys() - {path.name for path in files}:
            raise ValueError("One or more applied migrations are missing or renamed.")
        for path in files:
            sql = path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if path.name in known:
                if known[path.name] != digest:
                    raise ValueError(f"Already-applied migration was changed: {path.name}")
                continue
            # Psycopg accepts a batch of static DDL statements with no bound parameters.
            conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
            conn.execute(
                text("INSERT INTO audit.schema_migrations (version, source_sha256) VALUES (:version, :sha)"),
                {"version": path.name, "sha": digest},
            )
            applied.append(path.name)
    return applied


def main() -> int:
    """Report initialization status without printing connection details."""
    try:
        applied = initialize(get_engine())
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (SQLAlchemyError, OSError) as exc:
        print(f"Database initialization failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    print(f"Applied migrations: {', '.join(applied)}" if applied else "Database migrations are up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
