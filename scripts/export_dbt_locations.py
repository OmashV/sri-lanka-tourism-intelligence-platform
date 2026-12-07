"""Synchronize the dbt location seed with the ingestion location configuration."""

import argparse
import csv
from io import StringIO

from src.ingestion.extract_weather import LOCATIONS_FILE, PROJECT_ROOT, load_locations


SEED_FILE = PROJECT_ROOT / "dbt" / "seeds" / "locations.csv"


def seed_content() -> bytes:
    """Build the seed in location ID order with stable line endings."""
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("location_id", "latitude", "longitude"))
    for location in sorted(load_locations(LOCATIONS_FILE), key=lambda item: item.name):
        writer.writerow((location.name, location.latitude, location.longitude))
    return output.getvalue().encode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check the seed without rewriting it.")
    args = parser.parse_args()
    content = seed_content()
    if args.check:
        if not SEED_FILE.is_file() or SEED_FILE.read_text(encoding="utf-8") != content.decode("utf-8"):
            parser.exit(1, "Location seed is out of sync. Run python -m scripts.export_dbt_locations.\n")
        print("Location seed matches config/locations.json.")
        return
    SEED_FILE.parent.mkdir(parents=True, exist_ok=True)
    SEED_FILE.write_bytes(content)
    print(f"Wrote {SEED_FILE.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
