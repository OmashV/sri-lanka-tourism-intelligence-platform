# sri-lanka-tourism-intelligence-platform

A data engineering and business intelligence project for Sri Lanka's tourism
industry. The weather ingestion pipeline uses the
[Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api).

## Weather ingestion

From the project root, install the dependencies and run the extractor with Python 3.12.

```sh
python -m pip install -r requirements.txt
python src/ingestion/extract_weather.py --start-date 2025-01-01 --end-date 2025-03-31
```

Dates use `YYYY-MM-DD` and are inclusive. The defaults are `2025-01-01` and
`2025-12-31`. Destinations are read from `config/locations.json`. Each entry
has a unique `name` and numeric `latitude` and `longitude`. Names begin with a
lowercase letter or digit and may contain lowercase letters, digits, underscores,
and hyphens.

Each request fetches one destination and one month's selected dates in the
`Asia/Colombo` time zone. It requests daily maximum and minimum temperatures
and total precipitation. Requests use a 30-second timeout and up to three
retries with exponential backoff for HTTP 429, 500, 502, 503, and 504.

The extractor validates that the response contains exactly one record per
requested day and that the measurement arrays line up with those dates. It
saves the original response body at
`data/raw/weather/location={location}/year={year}/month={month}/weather.json`.
JSON `null` measurements are saved as received and logged with their dates.

Each file is written atomically. A successful rerun replaces the same
destination/month file. A narrower rerun for that month replaces the
previously saved wider range.

The extractor emits JSON log lines to standard error for saved partitions,
missing measurements, and failures. A failed partition leaves any existing
file for that partition in place, and the remaining partitions still run.
The exit code is `0` when every partition succeeds, `1` on configuration or
partition failure, and `2` for invalid CLI arguments.

## Unit tests

```sh
python -m pytest
```

The tests use mocked Open-Meteo responses and temporary output directories.
