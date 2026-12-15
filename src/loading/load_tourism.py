"""Read approved tourism snapshots and keep their published values intact."""

import hashlib
import json
import os
import re
import unicodedata
from functools import partial
from pathlib import Path
from typing import Any

from src.ingestion.extract_tourism import (
    COUNT_FIELDS,
    COUNTRY_CSV,
    COUNTRY_FIELDS,
    METRIC_FIELDS,
    MONTHLY_FIELDS,
    QUALITY_MARKER,
    SUMMARY_CSV,
    SUMMARY_FIELDS,
)
from src.ingestion.generate_bookings import CONFIG_FILE, LEGACY_TOURISM_DIR, check_quality
from src.ingestion.tourism_paths import resolve_tourism_output_dir

from .common import (
    AuditDocument,
    InvalidSource,
    Job,
    RowBatch,
    Snapshot,
    SourceFile,
    boolean,
    csv_rows,
    integer,
    numeric,
    required_text,
)


def normalized_label(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def market_key(region: str, subregion: str | None, country: str) -> str:
    """Hash normalized labels with their boundaries, including the Others geography."""
    labels = [normalized_label(label) for label in (region, subregion, country)]
    return hashlib.sha256(json.dumps(labels, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def require_tourism_path(path: Path) -> None:
    if Path(os.path.abspath(path)).is_relative_to(LEGACY_TOURISM_DIR):
        raise InvalidSource("Use the configured tourism_v2 directory for tourism loads.")


def published_fields(row: dict[str, Any], year: int, month: int) -> dict[str, Any]:
    """Convert the fields shared by the detailed and monthly-total CSVs."""
    if (integer(row.get("year"), "year"), integer(row.get("month"), "month")) != (year, month):
        raise InvalidSource("Tourism CSV row period does not match the partition.")
    result: dict[str, Any] = dict(
        year=year,
        month=month,
        source_file=required_text(row.get("source_file"), "source_file"),
        source_page=integer(row.get("source_page"), "source_page", 1),
    )
    for name in METRIC_FIELDS:
        value = row.get(name)
        if value in (None, "") and name not in MONTHLY_FIELDS:
            result[name] = None
        else:
            result[name] = integer(value, name) if name in COUNT_FIELDS else numeric(value, name)
    if result["arrivals_by_air"] + result["arrivals_by_sea"] != result["total_arrivals"]:
        raise InvalidSource("Tourism air and sea counts do not reconcile to the monthly total.")
    return result


def normalize_summary(row: dict[str, Any], year: int, month: int) -> dict[str, Any]:
    result = published_fields(row, year, month)
    for name in ("previous_year_arrivals", "summary_total_arrivals", "summary_previous_year_arrivals"):
        result[name] = integer(row.get(name), name)
    change = row.get("summary_yoy_change_pct")
    result.update(
        summary_yoy_change_pct=None if change in (None, "") else numeric(change, "summary_yoy_change_pct"),
        ytd_derived_from_monthly=boolean(
            str(row.get("ytd_derived_from_monthly")), "ytd_derived_from_monthly"
        ),
        summary_source_page=integer(row.get("summary_source_page"), "summary_source_page", 1),
    )
    if (
        result["total_arrivals"] != result["summary_total_arrivals"]
        or result["previous_year_arrivals"] != result["summary_previous_year_arrivals"]
    ):
        raise InvalidSource("Published national monthly totals disagree with the independent summary totals.")
    return result


def read_tourism(directory: Path, year: int, month: int, approvals: set[str]) -> Snapshot:
    """Validate the marker, country detail and national summary as one monthly snapshot."""
    require_tourism_path(directory)
    marker = SourceFile.read(directory / QUALITY_MARKER)
    report = marker.json_object()
    if report.get("status") not in ("PASS", "WARNING"):
        raise InvalidSource("Tourism partition does not have a usable quality status.")
    try:
        status = check_quality(report, year, month, approvals)
    except ValueError as exc:
        raise InvalidSource(str(exc)) from exc
    detail, summary = (SourceFile.read(directory / filename) for filename in (COUNTRY_CSV, SUMMARY_CSV))
    marker.verify_marker()
    raw_rows = csv_rows(detail, COUNTRY_FIELDS)
    if not raw_rows or len(raw_rows) != integer(
        report.get("detailed_record_count"), "detailed_record_count", 1
    ):
        raise InvalidSource("Tourism detail count disagrees with the quality report.")
    summary_rows = csv_rows(summary, SUMMARY_FIELDS)
    published_summary = report.get("monthly_summary")
    if (
        len(summary_rows) != 1
        or not isinstance(published_summary, dict)
        or not set(SUMMARY_FIELDS) <= published_summary.keys()
    ):
        raise InvalidSource("Tourism needs one complete monthly summary in the CSV and the quality report.")
    national = normalize_summary(summary_rows[0], year, month)
    if national != normalize_summary(published_summary, year, month):
        raise InvalidSource("Tourism summary CSV disagrees with the quality report.")
    raw_pages = report.get("country_table_pages")
    if not isinstance(raw_pages, list) or not raw_pages:
        raise InvalidSource("Tourism quality report is missing source pages.")
    pages = {integer(page, "country_table_pages", 1) for page in raw_pages}
    pdf = required_text(report.get("source_file"), "source_file")
    if national["source_file"] != pdf or national["source_page"] not in pages:
        raise InvalidSource("Tourism summary PDF lineage disagrees with the quality report.")

    rows = []
    seen: set[str] = set()
    named: set[str] = set()
    for raw in raw_rows:
        row = published_fields(raw, year, month)
        region = required_text(raw["region"], "region")
        subregion = raw["subregion"] or None
        country = required_text(raw["country"], "country")
        is_other = boolean(raw["is_other"], "is_other")
        key = market_key(region, subregion, country)
        name = normalized_label(country)
        if is_other != (name == "others"):
            raise InvalidSource("Tourism country label and is_other disagree.")
        if key in seen or name in named:
            raise InvalidSource("Tourism detail contains a duplicate market.")
        seen.add(key)
        if not is_other:
            named.add(name)
        if row["source_file"] != pdf or row["source_page"] not in pages:
            raise InvalidSource("Tourism detail PDF lineage disagrees with the quality report.")
        rows.append(
            dict(
                row,
                market_key=key,
                region=region,
                subregion=subregion,
                country=country,
                is_other=is_other,
                source_csv=detail.name,
                source_country_name=required_text(raw["source_country_name"], "source_country_name"),
            )
        )

    for name in (*MONTHLY_FIELDS, "previous_year_arrivals"):
        values = [row[name] for row in rows]
        if None not in values and sum(values) != national[name]:
            raise InvalidSource(f"Tourism detail and monthly summary disagree on {name}.")
    keys = {"year": year, "month": month}
    return Snapshot(
        (detail, summary, marker),
        (
            RowBatch("tourism_arrivals", rows, keys),
            RowBatch(
                "tourism_monthly_summary",
                [dict(national, validation_status=status, source_csv=summary.name)],
                keys,
            ),
        ),
        AuditDocument("data_quality_reports", marker, dict(keys, validation_status=status)),
    )


def tourism_jobs(year: int, root: Path | None = None, config: Path = CONFIG_FILE) -> list[Job]:
    """Require every reporting month and use the project's reviewed warning allowlist."""
    root = resolve_tourism_output_dir(root)
    require_tourism_path(root)
    periods = SourceFile.read(config).json_object().get("approved_warning_months")
    if not isinstance(periods, list) or any(
        not isinstance(period, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period)
        for period in periods
    ):
        raise InvalidSource("Invalid approved_warning_months configuration.")
    approvals = set(periods)
    return [
        Job(
            "tourism",
            f"year={year:04d}/month={month:02d}",
            partial(
                read_tourism,
                root / f"year={year:04d}" / f"month={month:02d}",
                year,
                month,
                approvals,
            ),
        )
        for month in range(1, 13)
    ]
