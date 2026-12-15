"""Load validated local source snapshots into PostgreSQL staging and audit."""

import argparse
import logging
from collections.abc import Sequence
from functools import partial
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from src.database.connection import get_engine

from .audit import load_tables, log_event, run_loading
from .load_bookings import booking_jobs
from .load_tourism import require_tourism_path, tourism_jobs
from .load_weather import weather_jobs

DISCOVERY = {"weather": weather_jobs, "tourism": tourism_jobs, "bookings": booking_jobs}


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments and return nonzero when a partition or the database fails."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=(*DISCOVERY, "all"))
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument(
        "--force", action="store_true", help="reload even when a source and its target still match"
    )
    parser.add_argument("--source-dir", type=Path, help="override the partition root for one dataset")
    args = parser.parse_args(argv)
    if not 1 <= args.year <= 9999:
        parser.error("--year must be between 1 and 9999")
    discover = DISCOVERY
    if args.source_dir is not None:
        if args.dataset == "all":
            parser.error("--source-dir requires a single dataset")
        try:
            require_tourism_path(args.source_dir)
        except ValueError as error:
            parser.error(str(error))
        discover = {args.dataset: partial(DISCOVERY[args.dataset], root=args.source_dir.absolute())}
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        engine = get_engine()
    except ValueError as exc:
        log_event(logging.ERROR, "database_configuration_error", error=str(exc))
        return 1
    try:
        return run_loading(engine, load_tables(engine), args.dataset, args.year, discover, force=args.force)
    except SQLAlchemyError as exc:
        log_event(
            logging.ERROR,
            "database_load_failed",
            error_type=type(exc).__name__,
            message="Check PostgreSQL availability and run the schema initialization command.",
        )
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
