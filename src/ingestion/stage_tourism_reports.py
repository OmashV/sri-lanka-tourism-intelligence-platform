"""Stage the supplied SLTDA report PDFs for a controlled source refresh."""

import argparse
import logging
import os
from pathlib import Path

from .extract_tourism import RAW_DIR
from .extract_weather import save_raw_data
from .tourism_paths import LEGACY_TOURISM_DIR


def stage_reports(year: int, output_dir: Path, *, source_dir: Path = RAW_DIR) -> int:
    """Require all twelve original reports and copy them into the run workspace."""
    source_dir = Path(os.path.abspath(source_dir))
    destination = Path(os.path.abspath(output_dir))
    if source_dir.is_relative_to(LEGACY_TOURISM_DIR) or destination.is_relative_to(LEGACY_TOURISM_DIR):
        raise ValueError("Use report directories outside the legacy processed tourism directory.")
    if destination.is_relative_to(source_dir) or source_dir.is_relative_to(destination):
        raise ValueError("Choose a refresh report directory outside the source datasets.")

    paths = [Path(f"year={year:04d}") / f"month={month:02d}" / "arrivals.pdf" for month in range(1, 13)]
    missing = [path.as_posix() for path in paths if not (source_dir / path).is_file()]
    if missing:
        raise ValueError(
            f"Missing original SLTDA reports under {source_dir}: {', '.join(missing)}. "
            "Supply the official PDFs before retrying. This pipeline does not download them."
        )

    for path in paths:
        save_raw_data((source_dir / path).read_bytes(), destination / path)
    return len(paths)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    if not 1000 <= args.year <= 9998:
        parser.error("use a reporting year between 1000 and 9998")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        count = stage_reports(args.year, args.output_dir)
    except (ValueError, OSError) as error:
        logging.error("Cannot stage SLTDA reports for %s. %s", args.year, error)
        return 2
    logging.info("Staged %s original SLTDA reports for %s in %s", count, args.year, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
