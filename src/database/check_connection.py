"""Check that the configured PostgreSQL database responds to a read-only query."""

import sys

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

if __package__:
    from .connection import get_engine
else:
    from connection import get_engine


def main() -> int:
    """Run SELECT 1 and report a useful result without printing credentials."""
    try:
        engine = get_engine()
        try:
            with engine.connect() as connection:
                result = connection.scalar(text("SELECT 1"))
        finally:
            engine.dispose()
    except ValueError as exc:
        print(f"PostgreSQL configuration error. {exc}", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        print(
            f"PostgreSQL connection check failed ({type(exc).__name__}). "
            "Check the service status and database settings in .env.",
            file=sys.stderr,
        )
        return 1

    if result != 1:
        print("PostgreSQL returned an unexpected result for SELECT 1.", file=sys.stderr)
        return 1
    print("PostgreSQL connection verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
