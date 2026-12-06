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

## Tourism ingestion

Place the original Sri Lanka Tourism Development Authority monthly arrivals reports
under `data/raw/tourism/year=YYYY/month=MM/arrivals.pdf`. Run from the project root
after installing `requirements.txt`.

```powershell
python src/ingestion/extract_tourism.py --year 2025
python src/ingestion/extract_tourism.py --year 2025 --month 05
python src/ingestion/extract_tourism.py --year 2025 --output-dir "data/processed/custom tourism"
```

The default output root is `data/processed/tourism_v2` under the project root.
`--output-dir` sets the root for one invocation. Relative overrides are based on
the current working directory. Downstream Python pipelines can import
`resolve_tourism_output_dir` from `src.ingestion.tourism_paths`. Call it with no
argument for the default, or pass the same override used for ingestion.

The year run processes discovered months in calendar order. It also checks months
with existing published output under the selected root so a removed source is
detected on a rerun. The extractor locates the country-of-residence table by its
section heading and table
headers, verifies the period from the summary and detail tables, and follows the
detail table to the national `TOTAL`. A fast text index selects candidate pages.
`pdfplumber` reads the table geometry, maps physical cells to logical columns, and
uses glyph coordinates when cells span columns or contain fragmented values.

Each validated partition is published under `<output-dir>/year=YYYY/month=MM/`.

| File | Contents |
| --- | --- |
| `country_arrivals.csv` | One country or `Others` bucket per row, with its SLTDA region and applicable subregion, monthly and YTD figures, original label, and one-based PDF page. |
| `monthly_summary.csv` | One national row with the published country-table figures, independent monthly summary figures, and page provenance for both sources. |
| `data_quality_report.json` | Partition status, totals, source pages, check counts by severity, and issues with rule, observed value, expected value, and source location. |

January's `ytd_arrivals`, `previous_year_ytd_arrivals`, and `ytd_change_pct` are
copied from the corresponding monthly fields because January is the first month
of the year. The national summary marks this with `ytd_derived_from_monthly`.
Blank CSV fields represent missing values. Printed zeros remain zero. Subtotals
are used for validation, and SLTDA's classifications and published figures are
preserved. For example, Egypt is under Middle East, and the spelling `Norther
Europe` is normalized to `Northern Europe`.

`PASS` and `WARNING` partitions are published. Warnings record discrepancies
found when comparing printed subtotals, historical and YTD figures, percentages
at their printed precision, and the independently published top-ten market counts. The
national YTD check uses monthly figures from January through the reporting month
in each PDF's summary table, so it also runs when a single month is requested.
An `ERROR` sends the fresh diagnostics and any extracted CSV data to
`<output-dir>/quarantine/year=YYYY/month=MM/`.

The extractor uses a per-partition lock and removes the previous quality report
before reading the source. It stages and verifies all three files, replaces the
two CSVs atomically, then installs `data_quality_report.json` as the completion
marker. A partition is usable only when that marker exists with status `PASS` or
`WARNING`. An interrupted run may leave CSVs in place with no completion marker.
The extractor retries Windows file sharing errors briefly, emits JSON logs on
standard error, and continues through the other months.
Exit codes are `0` when all requested partitions are published, `1` on a missing
or failed partition, and `2` for invalid CLI arguments. The `data/raw/` and
`data/processed/` contents and local `.env` configuration are ignored by Git.

### 2025 tourism data quality

All 12 monthly partitions in `data/processed/tourism_v2` published successfully,
with 1,032 detailed records, zero duplicates, 24 source warnings, and zero critical
errors. National totals reconciled to 2,362,521 arrivals for 2025 and 2,053,465 for
2024. Eight market-level differences between December's published YTD figures and
the sum of monthly detail offset at the national level. Calculate annual, regional,
YoY, and YTD analytics from validated monthly detail.
See the [2025 tourism data quality audit](docs/tourism_data_quality_audit.md) for
the warning details, calculation rules, and Windows output directory workaround.

## Synthetic hotel bookings

From the project root in PowerShell, use the project environment to generate
10,000 synthetic bookings for 2025 with seed 42 and five hotels in each of the
five destinations from `config/locations.json`.

```powershell
.\.venv\Scripts\python.exe .\src\ingestion\generate_bookings.py
.\.venv\Scripts\python.exe .\src\ingestion\generate_bookings.py --year 2025 --records 10000 --seed 42 --tourism-dir .\data\processed\tourism_v2 --output-dir .\data\raw\bookings
```

The generator uses the shared tourism output path, `data/processed/tourism_v2`
by default. All 12 partitions must contain the quality report and both CSVs.
It accepts `PASS` and the reviewed `WARNING` months listed in
[`config/booking_simulation.json`](config/booking_simulation.json) when the
checks report zero critical errors and the monthly counts reconcile. The
default configuration includes all ten reviewed 2025 warning months.

National SLTDA arrivals supply the weights for simulated hotel demand.
The generator divides the requested count among months in proportion to the
sum of each month's country-level `total_arrivals`. It uses largest-remainder
rounding to preserve the exact requested count. Within each month it samples
countries using the same monthly count field. It pools the source `Others`
buckets into `Unspecified` and retains their combined weight.

The simulation configuration defines destination and room type weights, base
room rates, destination price multipliers, rate variation, booking channel
weights, and cancellation and no-show probabilities. Use `--config PATH` to
run with a different assumptions file. Statuses use October 1 of the selected
year by default. Change `reference_month_day` in the configuration or pass
`--reference-date YYYY-MM-DD` for a specific date. A `scheduled` booking has a
booking date after that reference date. `confirmed` bookings are pending,
`checked_in` and `completed` bookings are paid, and `cancelled` and `no_show`
use `not_charged`.

The generator writes `data/raw/bookings/year=YYYY/month=MM/bookings.csv` by
check-in month. `--output-dir` changes the output root. The year-level
`dataset_metadata.json` records the seed, row counts, source paths and
checksums, simulation assumptions, and 25-hotel catalog. Membership in the
catalog is stable even with a small sample. Identical inputs, seed, and pinned
dependencies reproduce the same files. Reruns replace files atomically and
publish the metadata last as the completion marker. Months with zero sampled
bookings contain a header-only CSV.

`total_amount_usd` is the full booking value, including on cancelled bookings.
For simulated realized revenue, sum only rows with `booking_status=completed`
and `payment_status=paid`. The dataset contains synthetic IDs and categorical
payment statuses.

## Tests

```sh
python -m pytest -ra
python -m pytest -m 'not pdf_integration'
python -m pytest -ra -m pdf_integration
```

Weather unit tests use mocked Open-Meteo responses. Tourism unit tests use
synthetic cells and temporary output directories. Booking tests use temporary
tourism fixtures and temporary output directories and can be run with
`python -m pytest tests/test_generate_bookings.py`. The PDF integration tests use
the 12 original 2025 reports and verify the national totals, table pages, and
known published discrepancies. A missing PDF is reported as `SKIPPED` with its
month and is excluded from the pass count.
