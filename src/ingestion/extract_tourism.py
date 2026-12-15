"""Extract and validate SLTDA monthly tourist-arrival reports."""

import argparse
import csv
import json
import logging
import os
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep

import pdfplumber
import pypdfium2
from pdfplumber import utils
from pdfplumber.page import Page
from pdfplumber.table import Table

if __package__:
    from .tourism_paths import (
        DEFAULT_TOURISM_OUTPUT_DIR,
        LEGACY_TOURISM_DIR,
        PROJECT_ROOT,
        resolve_tourism_output_dir,
    )
else:
    from tourism_paths import (
        DEFAULT_TOURISM_OUTPUT_DIR,
        LEGACY_TOURISM_DIR,
        PROJECT_ROOT,
        resolve_tourism_output_dir,
    )

RAW_DIR = PROJECT_ROOT / "data" / "raw" / "tourism"
LOGGER = logging.getLogger(__name__)
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
MONTH_NUMBER = {name.lower(): index for index, name in enumerate(MONTHS, 1)}
PERIOD = re.compile(r"(" + "|".join(MONTH_NUMBER) + r")(\d{4})")
COUNTRY_HEADING = "internationaltouristarrivalsbycountryofresidence"
REPORT_HEADING = r"monthlytouristarrivals?report"
REGIONS = ("Americas", "Africa", "Asia & Pacific", "Europe", "Middle East")
SUBREGIONS = {
    "Americas": ("North America", "Caribbean & Central America", "South America"),
    "Africa": ("North Africa", "Sub-Saharan Africa"),
    "Asia & Pacific": ("North East Asia", "South East Asia", "Oceania", "South Asia"),
    "Europe": (
        "Northern Europe",
        "Western Europe",
        "Central/Eastern Europe",
        "Southern/Mediterranean Europe",
    ),
    "Middle East": (),
}
COUNTRIES = (
    "Afghanistan",
    "Argentina",
    "Australia",
    "Austria",
    "Bahrain",
    "Bangladesh",
    "Belarus",
    "Belgium",
    "Bhutan",
    "Brazil",
    "Cambodia",
    "Canada",
    "Chile",
    "China",
    "Colombia",
    "Costa Rica",
    "Czech Republic",
    "Denmark",
    "Egypt",
    "Estonia",
    "Finland",
    "France",
    "Germany",
    "Greece",
    "Hungary",
    "India",
    "Indonesia",
    "Iran",
    "Iraq",
    "Israel",
    "Italy",
    "Jamaica",
    "Japan",
    "Jordan",
    "Kazakhstan",
    "Kenya",
    "Kuwait",
    "Lebanon",
    "Lithuania",
    "Malaysia",
    "Maldives",
    "Mauritius",
    "Mexico",
    "Morocco",
    "Myanmar",
    "Nepal",
    "Netherlands",
    "New Zealand",
    "Nigeria",
    "Norway",
    "Oman",
    "Pakistan",
    "Philippines",
    "Poland",
    "Portugal",
    "Qatar",
    "Romania",
    "Russia",
    "Saudi Arabia",
    "Singapore",
    "Slovakia",
    "South Africa",
    "South Korea",
    "Spain",
    "Sudan",
    "Sweden",
    "Switzerland",
    "Thailand",
    "Turkey",
    "Ukraine",
    "United Arab Emirates",
    "United Kingdom",
    "United States",
    "Vietnam",
    "Others",
)


def label_key(value: str) -> str:
    """Match fragmented labels against known spellings without guessing new names."""
    return re.sub(r"[^a-z0-9]", "", value.casefold())


LABELS = {
    label_key(name): name
    for name in (*REGIONS, *(s for values in SUBREGIONS.values() for s in values), *COUNTRIES, "Total")
}
LABELS.update({"northereurope": "Northern Europe", "russianfederation": "Russia"})
MISSING = {"", "-", "–", "—", "−", "_", "n/a"}
COUNT_PATTERN = r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)"


def normalize_label(value: str) -> str:
    """Apply the SLTDA label mappings and retain unknown spellings for review."""
    return LABELS.get(label_key(value), " ".join(value.split()))


def parse_count(value: str) -> int | None:
    """Read one integer cell, preserving a blank or placeholder as missing."""
    value = value.strip()
    if value.casefold() in MISSING:
        return None
    value = re.sub(r"\s*,\s*", ",", value).replace("−", "-")
    if not re.fullmatch(COUNT_PATTERN, value):
        raise ValueError(f"invalid count {value!r}")
    return int(value.replace(",", ""))


def parse_percentage(value: str) -> Decimal | None:
    """Read a printed percentage and retain its decimal precision for validation."""
    value = value.strip()
    if value.casefold() in MISSING:
        return None
    value = value.removesuffix("%").strip().replace("−", "-")
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1].strip().removesuffix("%").strip()
    value = re.sub(r"\s*([,.])\s*", r"\1", value)
    if not re.fullmatch(COUNT_PATTERN + r"(?:\.\d+)?", value):
        raise ValueError(f"invalid percentage {value!r}")
    return Decimal(value.replace(",", ""))


@dataclass(frozen=True)
class Metrics:
    """The eight logical numeric fields, including the three YTD fields."""

    arrivals_by_air: int | None = None
    arrivals_by_sea: int | None = None
    total_arrivals: int | None = None
    previous_year_arrivals: int | None = None
    yoy_change_pct: Decimal | None = None
    ytd_arrivals: int | None = None
    previous_year_ytd_arrivals: int | None = None
    ytd_change_pct: Decimal | None = None


METRIC_FIELDS = tuple(Metrics.__dataclass_fields__)
COUNT_FIELDS = tuple(name for name in METRIC_FIELDS if not name.endswith("_pct"))
MONTHLY_FIELDS = COUNT_FIELDS[:3]
COUNTRY_FIELDS = (
    "year",
    "month",
    "region",
    "subregion",
    "country",
    *METRIC_FIELDS,
    "is_other",
    "source_country_name",
    "source_file",
    "source_page",
)
SUMMARY_FIELDS = (
    "year",
    "month",
    *METRIC_FIELDS,
    "ytd_derived_from_monthly",
    "summary_total_arrivals",
    "summary_previous_year_arrivals",
    "summary_yoy_change_pct",
    "source_file",
    "source_page",
    "summary_source_page",
)
COUNTRY_CSV = "country_arrivals.csv"
SUMMARY_CSV = "monthly_summary.csv"
QUALITY_MARKER = "data_quality_report.json"
STAGING_PREFIX = ".tourism-stage-"
PUBLISH_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4)


@dataclass(frozen=True)
class CellRow:
    """A logical PDF row with text and one-based page coordinates."""

    label: str
    values: tuple[str, ...]
    page: int
    top: float


@dataclass(frozen=True)
class ArrivalRow:
    """Published figures and SLTDA hierarchy for a detail or subtotal row."""

    kind: str
    name: str
    region: str | None
    subregion: str | None
    metrics: Metrics
    source: CellRow

    @property
    def key(self) -> tuple[str | None, str | None, str]:
        """Keep similarly named buckets distinct within the source hierarchy."""
        return self.region, self.subregion, self.name


@dataclass(frozen=True)
class Partition:
    """The expected report period and PDF path."""

    year: int
    month: int
    path: Path

    @property
    def relative_path(self) -> Path:
        """Return the year and month directory names used for output."""
        return Path(f"year={self.year:04d}") / f"month={self.month:02d}"

    @property
    def source_file(self) -> str:
        """Use a portable project-relative source filename when possible."""
        if self.path.is_relative_to(PROJECT_ROOT):
            return self.path.relative_to(PROJECT_ROOT).as_posix()
        return self.path.as_posix()


class Severity(StrEnum):
    """Validation status from successful comparison to failed partition."""

    PASS = "PASS"
    WARNING = "WARNING"
    ERROR = "ERROR"


@dataclass
class Quality:
    """Collect comparison counts and individual validation issues."""

    partition: Partition
    checks: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    issues: list[dict[str, object]] = field(default_factory=list)

    @property
    def status(self) -> Severity:
        """Return the highest severity observed for the partition."""
        if any(counts[Severity.ERROR] for counts in self.checks.values()):
            return Severity.ERROR
        return Severity.WARNING if self.issues else Severity.PASS

    def record(
        self,
        rule: str,
        ok: bool,
        severity: Severity,
        observed: object,
        expected: object,
        source: CellRow | int | None = None,
    ) -> None:
        """Count a check and record its evidence when the comparison fails."""
        self.checks[rule][Severity.PASS if ok else severity] += 1
        if ok:
            return
        location: dict[str, object] = {"file": self.partition.source_file, "page": source}
        if isinstance(source, CellRow):
            location.update(page=source.page, row=source.label, top=round(source.top, 2))
        self.issues.append(
            dict(severity=severity, rule=rule, observed=observed, expected=expected, source_location=location)
        )


Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Layout:
    """Logical column boundaries and the end of the table header."""

    edges: tuple[float, ...]
    body_top: float
    period: str | None = None
    previous_year: str | None = None


def grid_rows(table: Table) -> list[list[tuple[Box, str]]]:
    """Return extracted cell text alongside physical bounding boxes."""
    return [
        [(box, text or "") for box, text in zip(row.cells, values) if box]
        for row, values in zip(table.rows, table.extract())
    ]


def read_box(page: Page, box: Box, *, numeric: bool = False) -> str:
    """Read glyphs by center so a physical cell spanning columns can be split."""
    x0, top, x1, bottom = box
    chars = [
        c
        for c in page.chars
        if c["size"] >= 4
        and x0 <= (c["x0"] + c["x1"]) / 2 < x1
        and top <= (c["top"] + c["bottom"]) / 2 < bottom
    ]
    if numeric:
        # Some pages contain space glyphs overlaid on the actual digits. Recover
        # token boundaries from physical spacing within this logical column.
        chars = [c for c in chars if not c["text"].isspace()]
    text = utils.extract_text(chars, x_tolerance=2.5, y_tolerance=3).strip()
    if numeric and "\n" in text:
        lines = text.splitlines()
        # A repeated text layer can print the same complete value twice in one
        # cell. Preserve differing lines so the parser can flag an ambiguity.
        if len(set(lines)) == 1:
            return lines[0]
    return text


def country_layout(table: Table, rows: list[list[tuple[Box, str]]]) -> Layout | None:
    """Identify the country grid by its merged period headers and numeric labels."""
    for index, row in enumerate(rows):
        roles = {label_key(text): box for box, text in row if text}
        if not {"byair", "bysea", "total"} <= roles.keys():
            continue
        air, sea, total = (roles[role] for role in ("byair", "bysea", "total"))
        upper = [cell for header_row in rows[:index] for cell in header_row if cell[1]]
        comparison = sorted((box, label_key(text)) for box, text in upper if box[0] >= total[2] - 1)
        headers = [text for _, text in comparison]
        if len(headers) not in (2, 5) or "touristarrivals" not in headers[0]:
            continue
        if "upto" in headers[0] or "change" not in headers[1]:
            continue
        if len(headers) == 5 and not (
            all("touristarrivalsupto" in text for text in headers[2:4]) and "changeupto" in headers[4]
        ):
            continue
        periods = [
            label_key(text) for box, text in upper if abs(box[0] - air[0]) < 2 and abs(box[2] - total[2]) < 2
        ]
        previous = re.search(r"\d{4}$", headers[0])
        edges = (table.bbox[0], air[0], sea[0], total[0], *(box[0] for box, _ in comparison), table.bbox[2])
        return Layout(
            edges,
            total[3],
            next((p for p in periods if PERIOD.fullmatch(p)), None),
            previous[0] if previous else None,
        )
    return None


def normalize_grid(
    page: Page, table: Table, rows: list[list[tuple[Box, str]]], layout: Layout, label_column: int = 0
) -> Iterator[CellRow]:
    """Project grid cells into header bands and recover split or spanning cells."""
    columns = list(zip(layout.edges, layout.edges[1:]))
    data_rows = []
    for row in rows:
        cells = [box for box, _ in row if box[1] >= layout.body_top - 1]
        # A label-only physical row is often the second line of a merged label.
        # The reported numeric cells identify the actual data-bearing row.
        left = columns[label_column][1]
        numeric = [box for box in cells if (box[0] + box[2]) / 2 >= left and box[2] > left]
        if numeric:
            data_rows.append((min(box[1] for box in numeric), max(box[3] for box in numeric), row))
    pending = None
    for index, (top, bottom, row) in enumerate(data_rows):
        next_top = data_rows[index + 1][0] if index + 1 < len(data_rows) else table.bbox[3]
        x0, x1 = columns[label_column]
        label = read_box(page, (x0, top, x1, next_top))
        values = []
        for column, (x0, x1) in enumerate(columns):
            if column == label_column:
                continue
            physical = [
                (box, value)
                for box, value in row
                if box[1] >= layout.body_top - 1 and box[0] < x1 - 1 and box[2] > x0 + 1
            ]
            if len(physical) == 1:
                box, value = physical[0]
                if box[0] >= x0 - 1 and box[2] <= x1 + 1 and not re.search(r"\s", value):
                    values.append(value)
                    continue
            values.append(read_box(page, (x0, top, x1, min(bottom, next_top)), numeric=True))
        if not (label or any(values)):
            continue
        label = " ".join(label.split())
        if pending and not any(values) and label_key(f"{pending.label} {label}") in LABELS:
            pending = replace(pending, label=f"{pending.label} {label}")
            continue
        if pending:
            yield pending
        pending = CellRow(label, tuple(values), page.page_number, top)
    if pending:
        yield pending


def read_summary(page: Page, tables: Sequence[Table]) -> tuple[str, str, list[CellRow]] | None:
    """Find the summary grid and its independently published monthly figures."""
    for table in tables:
        rows = grid_rows(table)
        for row in rows:
            titles = [(box, label_key(value)) for box, value in row if value]
            names = [title for _, title in titles]
            if (
                len(names) != 4
                or names[0] != "month"
                or not all(re.fullmatch(r"\d{4}", year) for year in names[1:3])
            ):
                continue
            # Header cells may be inset within their true columns. Midpoints between
            # their edges reconstruct the separators without borrowing values from charts.
            edges = (
                table.bbox[0],
                *((a[2] + b[0]) / 2 for (a, _), (b, _) in zip(titles, titles[1:])),
                table.bbox[2],
            )
            layout = Layout(edges, max(box[3] for box, _ in titles))
            if "change" not in label_key(
                read_box(page, (edges[3], titles[0][0][1], edges[4], layout.body_top))
            ):
                continue
            return names[2], names[1], list(normalize_grid(page, table, rows, layout))
    return None


def read_top_markets(page: Page, tables: Sequence[Table]) -> list[CellRow]:
    """Use a ranked monthly table only when all ten markets can be identified."""
    for table in tables:
        rows = grid_rows(table)
        for row in rows:
            roles = {
                label_key(text): box
                for box, text in sorted(row, key=lambda cell: cell[0][2] - cell[0][0])
                if text
            }
            if not {"byair", "bysea", "total"} <= roles.keys():
                continue
            air, sea, total = (roles[role] for role in ("byair", "bysea", "total"))
            headers = [(box, label_key(value)) for upper in rows for box, value in upper if box[1] < total[3]]
            names = [box for box, value in headers if value == "countryofresidence"]
            if not names or not any(value == "rank" for _, value in headers):
                continue
            edges = (table.bbox[0], names[0][0], air[0], sea[0], total[0], total[2], table.bbox[2])
            ranked = list(normalize_grid(page, table, rows, Layout(edges, total[3]), label_column=1))
            if len(ranked) == 10 and [r.values[0] for r in ranked] == list(map(str, range(1, 11))):
                return ranked
    return []


@dataclass
class Report:
    """Keep the distinct values read from the report for reconciliation."""

    details: list[ArrivalRow] = field(default_factory=list)
    subtotals: list[ArrivalRow] = field(default_factory=list)
    national: ArrivalRow | None = None
    country_pages: list[int] = field(default_factory=list)
    summary: dict[int, Metrics] = field(default_factory=dict)
    summary_rows: dict[int, CellRow] = field(default_factory=dict)
    summary_total: int | None = None
    summary_total_source: CellRow | None = None
    top_markets: list[CellRow] = field(default_factory=list)


def read_value(
    value: str, name: str, source: CellRow, quality: Quality, severity: Severity
) -> int | Decimal | None:
    """Validate numeric syntax and report malformed cells with their location."""
    try:
        parser = parse_percentage if name.endswith("_pct") else parse_count
        result = parser(value)
    except ValueError:
        result = None
        quality.record(
            "numeric_format",
            False,
            severity,
            {name: value},
            "one printed number or a missing-value marker",
            source,
        )
    return result


def read_metrics(row: CellRow, kind: str, quality: Quality) -> Metrics:
    """Read numeric fields without imputing counts from other columns."""
    values = {}
    for name, value in zip(METRIC_FIELDS, row.values, strict=len(row.values) == 8):
        is_critical = kind in {"detail", "national"} and name in MONTHLY_FIELDS
        values[name] = read_value(
            value, name, row, quality, Severity.ERROR if is_critical else Severity.WARNING
        )
    if len(row.values) == 5 and quality.partition.month == 1:
        values.update(
            ytd_arrivals=values["total_arrivals"],
            previous_year_ytd_arrivals=values["previous_year_arrivals"],
            ytd_change_pct=values["yoy_change_pct"],
        )
    return Metrics(**values)


@dataclass
class Hierarchy:
    """Track the active SLTDA region and subregion across page boundaries."""

    region: str | None = None
    subregion: str | None = None

    def add(self, row: CellRow, quality: Quality) -> ArrivalRow:
        """Classify a published row and update the context for the next one."""
        name = normalize_label(row.label)
        kind = "detail"
        if name == "Total":
            return ArrivalRow("national", name, None, None, read_metrics(row, "national", quality), row)
        if name in REGIONS:
            self.region, self.subregion = name, None
            kind = "region"
        elif any(name in subregions for subregions in SUBREGIONS.values()):
            self.subregion = name
            quality.record(
                "geographical_hierarchy",
                name in SUBREGIONS.get(self.region, ()),
                Severity.ERROR,
                [self.region, name],
                "published subregion under its SLTDA region",
                row,
            )
            kind = "subregion"
        return ArrivalRow(kind, name, self.region, self.subregion, read_metrics(row, kind, quality), row)


def load_summary(data: tuple[str, str, list[CellRow]], report: Report, quality: Quality) -> None:
    """Retain summary figures keyed by calendar month and verify their years."""
    year, previous, rows = data
    if not rows:
        return
    expected_years = [str(quality.partition.year), str(quality.partition.year - 1)]
    quality.record(
        "summary_reporting_years",
        [year, previous] == expected_years,
        Severity.ERROR,
        [year, previous],
        expected_years,
        rows[0].page,
    )
    for row in rows:
        prior, current, change = row.values
        month = MONTH_NUMBER.get(label_key(row.label))
        if month:
            quality.record(
                "summary_unique_month",
                month not in report.summary,
                Severity.ERROR,
                month,
                "one row per month in the summary",
                row,
            )
            severity = Severity.ERROR if month == quality.partition.month else Severity.WARNING
            report.summary[month] = Metrics(
                total_arrivals=read_value(current, "total_arrivals", row, quality, severity),
                previous_year_arrivals=read_value(prior, "previous_year_arrivals", row, quality, severity),
                yoy_change_pct=read_value(change, "yoy_change_pct", row, quality, Severity.WARNING),
            )
            report.summary_rows[month] = row
        elif label_key(row.label) == "total":
            report.summary_total = read_value(current, "ytd_arrivals", row, quality, Severity.WARNING)
            report.summary_total_source = row


def heading_index(path: Path) -> dict[int, list[str]]:
    """Index headings without parsing the illustrations and charts as table geometry."""
    index = {}
    try:
        with closing(pypdfium2.PdfDocument(path)) as pdf:
            for number, page in enumerate(pdf, 1):
                with closing(page), closing(page.get_textpage()) as text_page:
                    index[number] = [label_key(line) for line in text_page.get_text_bounded().splitlines()]
    except pypdfium2.PdfiumError:
        return {}
    return index


def has_summary_heading(lines: Sequence[str]) -> bool:
    return "summary" in lines or any(line.startswith("table1monthlytouristarrivals") for line in lines)


def has_country_heading(lines: Sequence[str]) -> bool:
    return any(re.fullmatch(COUNTRY_HEADING + r"(?:\d{4})?", line) for line in lines)


def has_top_markets_heading(lines: Sequence[str]) -> bool:
    return any(line.startswith("table2toptensourcemarkets") for line in lines)


def running_periods(lines: Sequence[str]) -> set[str]:
    """Read complete report titles, excluding dates in prose and chart labels."""
    return {
        match[1] + match[2]
        for line in lines
        if (match := re.fullmatch(REPORT_HEADING + PERIOD.pattern, line))
    }


def extract_report(quality: Quality) -> Report:
    """Locate the summary and country tables by their headings and grid structure."""
    partition = quality.partition
    expected = f"{MONTHS[partition.month - 1]}{partition.year}".lower()
    hierarchy = Hierarchy()
    report = Report()
    index = heading_index(partition.path)
    use_index = any(map(has_summary_heading, index.values())) and any(
        map(has_country_heading, index.values())
    )
    with pdfplumber.open(partition.path) as pdf:
        for original in pdf.pages:
            number = original.page_number
            hints = index.get(number, [])
            if use_index and not (
                report.country_pages
                or has_summary_heading(hints)
                or has_country_heading(hints)
                or has_top_markets_heading(hints)
            ):
                continue
            page = original.dedupe_chars(tolerance=0.5, extra_attrs=())
            lines = [label_key(line["text"]) for line in page.extract_text_lines(return_chars=False)]
            if not use_index:
                index[number] = lines
            if not report.summary and (has_summary_heading(lines) or has_summary_heading(hints)):
                data = read_summary(page, page.find_tables())
                if data:
                    load_summary(data, report, quality)
                    periods = running_periods(lines) or running_periods(hints)
                    quality.record(
                        "reporting_period",
                        periods == {expected},
                        Severity.ERROR,
                        sorted(periods),
                        [expected],
                        number,
                    )
            if not report.top_markets and (has_top_markets_heading(lines) or has_top_markets_heading(hints)):
                report.top_markets = read_top_markets(page, page.find_tables())

            if report.country_pages or has_country_heading(lines) or has_country_heading(hints):
                for table in page.find_tables():
                    rows = grid_rows(table)
                    layout = country_layout(table, rows)
                    if layout is None:
                        continue
                    report.country_pages.append(page.page_number)
                    quality.record(
                        "country_table_reporting_period",
                        layout.period == expected and layout.previous_year == str(partition.year - 1),
                        Severity.ERROR,
                        [layout.period, layout.previous_year],
                        [expected, str(partition.year - 1)],
                        page.page_number,
                    )
                    quality.record(
                        "country_table_layout",
                        len(layout.edges) == (7 if partition.month == 1 else 10),
                        Severity.ERROR,
                        len(layout.edges) - 1,
                        6 if partition.month == 1 else 9,
                        page.page_number,
                    )
                    for cell in normalize_grid(page, table, rows, layout):
                        arrival = hierarchy.add(cell, quality)
                        if arrival.kind == "national":
                            report.national = arrival
                            break
                        (report.details if arrival.kind == "detail" else report.subtotals).append(arrival)
                    break
                else:
                    if report.country_pages:
                        quality.record(
                            "country_table_continuation",
                            False,
                            Severity.ERROR,
                            page.page_number,
                            "next country table page or national total",
                            page.page_number,
                        )
                        break
            page.close()
            original.close()
            if report.national:
                break
    for number, lines in index.items():
        for period in sorted(running_periods(lines) - {expected}):
            quality.record("running_header_period", False, Severity.WARNING, period, expected, number)
    return report


def sum_complete(values: Iterator[int | None]) -> int | None:
    """Return an exact sum only when every contributing value was present."""
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def reconcile(
    quality: Quality,
    rule: str,
    field_name: str,
    published: int | None,
    computed: int | None,
    source: CellRow,
    severity: Severity = Severity.WARNING,
) -> None:
    """Compare two counts without letting absent values count as agreement."""
    quality.record(
        rule,
        published is not None and computed is not None and published == computed,
        severity,
        {field_name: published},
        {field_name: computed},
        source,
    )


def validate_percentages(metrics: Metrics, source: CellRow, quality: Quality) -> None:
    """Check published percentage changes at the precision printed in the PDF."""
    for name, value, previous, printed in (
        ("yoy_change_pct", metrics.total_arrivals, metrics.previous_year_arrivals, metrics.yoy_change_pct),
        ("ytd_change_pct", metrics.ytd_arrivals, metrics.previous_year_ytd_arrivals, metrics.ytd_change_pct),
    ):
        if name == "ytd_change_pct" and quality.partition.month == 1:
            continue
        if value is None or not previous:
            continue
        if printed is None:
            if value != previous:
                quality.record(
                    "missing_percentage",
                    False,
                    Severity.WARNING,
                    {name: None},
                    "published percentage when the counts differ and the prior count is positive",
                    source,
                )
            continue
        calculated = Decimal(value - previous) * 100 / previous
        tolerance = Decimal(5).scaleb(printed.as_tuple().exponent - 1)
        quality.record(
            "published_percentage",
            abs(printed - calculated) <= tolerance,
            Severity.WARNING,
            {name: printed},
            {name: calculated.quantize(Decimal("0.000001")), "tolerance_pct_points": tolerance},
            source,
        )


def validate_counts(row: ArrivalRow, quality: Quality) -> None:
    """Check required current-month values and preserve optional missing counts."""
    critical = row.kind in {"detail", "national"}
    for name in COUNT_FIELDS:
        count = getattr(row.metrics, name)
        required = critical and name in MONTHLY_FIELDS
        quality.record(
            "required_fields" if required else "optional_counts",
            count is not None,
            Severity.ERROR if required else Severity.WARNING,
            {name: count},
            f"published {name}",
            row.source,
        )
        if count is not None:
            quality.record(
                "non_negative_counts",
                count >= 0,
                Severity.ERROR if critical else Severity.WARNING,
                {name: count},
                "non-negative integer",
                row.source,
            )
    air, sea = row.metrics.arrivals_by_air, row.metrics.arrivals_by_sea
    reconcile(
        quality,
        f"{row.kind}_air_plus_sea",
        "total_arrivals",
        row.metrics.total_arrivals,
        None if air is None or sea is None else air + sea,
        row.source,
        Severity.ERROR if critical else Severity.WARNING,
    )


def validate_report(report: Report, quality: Quality) -> None:
    """Validate detailed rows, source subtotals and independent summary figures."""
    month = quality.partition.month
    details, national = report.details, report.national
    quality.record(
        "required_fields",
        bool(details) and national is not None and month in report.summary,
        Severity.ERROR,
        {
            "detail_rows": len(details),
            "national_total": national is not None,
            "summary_month": month in report.summary,
        },
        "detailed rows, a national total and the requested month in the summary",
        report.country_pages[-1] if report.country_pages else None,
    )
    seen: set[str | tuple[str | None, str | None, str]] = set()
    for row in details:
        key = row.key if row.name == "Others" else row.name.casefold()
        quality.record(
            "duplicate_detail",
            key not in seen,
            Severity.ERROR,
            key,
            "unique market (with geographic context for Others)",
            row.source,
        )
        seen.add(key)
        quality.record(
            "required_fields",
            bool(row.name)
            and row.region in REGIONS
            and (
                row.subregion in SUBREGIONS[row.region]
                or (not SUBREGIONS[row.region] and row.subregion is None)
            ),
            Severity.ERROR,
            row.key,
            "market with its SLTDA region and applicable subregion",
            row.source,
        )
        quality.record(
            "unexpected_country_label",
            row.name in COUNTRIES,
            Severity.WARNING,
            row.name,
            "known SLTDA market label",
            row.source,
        )

    for row in (*details, *report.subtotals, *((national,) if national else ())):
        validate_counts(row, quality)
        validate_percentages(row.metrics, row.source, quality)

    for subtotal in report.subtotals:
        group = [
            row
            for row in details
            if row.region == subtotal.region
            and (subtotal.kind == "region" or row.subregion == subtotal.subregion)
        ]
        for name in COUNT_FIELDS:
            reconcile(
                quality,
                f"{subtotal.kind}_subtotal",
                name,
                getattr(subtotal.metrics, name),
                sum_complete(getattr(row.metrics, name) for row in group),
                subtotal.source,
            )

    if national:
        for name in COUNT_FIELDS:
            reconcile(
                quality,
                "national_detail_monthly" if name in MONTHLY_FIELDS else "national_detail_other",
                name,
                getattr(national.metrics, name),
                sum_complete(getattr(row.metrics, name) for row in details),
                national.source,
                Severity.ERROR if name in MONTHLY_FIELDS else Severity.WARNING,
            )
        validate_summary(report, national, quality)
    validate_top_markets(report, quality)


def validate_summary(report: Report, national: ArrivalRow, quality: Quality) -> None:
    """Compare national monthly values and independently sum the year-to-date rows."""
    month = quality.partition.month
    current = report.summary.get(month)
    if current:
        source = report.summary_rows[month]
        for name in ("total_arrivals", "previous_year_arrivals"):
            published = getattr(current, name)
            quality.record(
                "summary_required_counts",
                published is not None and published >= 0,
                Severity.ERROR,
                {name: published},
                "published non-negative count",
                source,
            )
            reconcile(
                quality,
                "national_monthly_summary",
                name,
                getattr(national.metrics, name),
                published,
                national.source,
                Severity.ERROR,
            )
        validate_percentages(current, source, quality)

    for monthly, ytd in (
        ("total_arrivals", "ytd_arrivals"),
        ("previous_year_arrivals", "previous_year_ytd_arrivals"),
    ):
        summed = sum_complete(
            getattr(report.summary.get(index, Metrics()), monthly) for index in range(1, month + 1)
        )
        if summed is None:
            quality.record(
                "national_ytd_coverage",
                False,
                Severity.WARNING,
                None,
                f"complete January through {MONTHS[month - 1]} series for {monthly}",
                report.summary_rows.get(month),
            )
            continue
        reconcile(
            quality, "national_ytd_from_months", ytd, getattr(national.metrics, ytd), summed, national.source
        )
        if monthly == "total_arrivals" and report.summary_total_source:
            reconcile(
                quality,
                "summary_ytd_from_months",
                ytd,
                report.summary_total,
                summed,
                report.summary_total_source,
            )


def validate_top_markets(report: Report, quality: Quality) -> None:
    """Compare the ten published monthly markets where the numbered table is readable."""
    if not report.top_markets:
        quality.record(
            "top_ten_coverage",
            False,
            Severity.WARNING,
            0,
            "ten usable ranks in the published monthly market table",
        )
        return
    details = {row.name: row for row in report.details if row.name != "Others"}
    for market in report.top_markets:
        name = normalize_label(market.label)
        row = details.get(name)
        quality.record(
            "top_ten_market",
            row is not None,
            Severity.WARNING,
            name,
            "market present in the country table",
            market,
        )
        if row is not None:
            for field_name, value in zip(COUNT_FIELDS[:4], market.values[1:], strict=True):
                published = read_value(value, field_name, market, quality, Severity.WARNING)
                reconcile(
                    quality, "top_ten_counts", field_name, published, getattr(row.metrics, field_name), market
                )


def country_record(row: ArrivalRow, partition: Partition) -> dict[str, object]:
    """Serialize a country row with its original spelling and one-based page."""
    return dict(
        year=partition.year,
        month=partition.month,
        region=row.region,
        subregion=row.subregion,
        country=row.name,
        **asdict(row.metrics),
        is_other=str(row.name == "Others").lower(),
        source_country_name=row.source.label,
        source_file=partition.source_file,
        source_page=row.source.page,
    )


def summary_record(report: Report, partition: Partition) -> dict[str, object] | None:
    """Serialize both national figures and the separate monthly summary comparison."""
    if report.national is None:
        return None
    summary = report.summary.get(partition.month, Metrics())
    source = report.summary_rows.get(partition.month)
    return dict(
        year=partition.year,
        month=partition.month,
        **asdict(report.national.metrics),
        ytd_derived_from_monthly=str(partition.month == 1).lower(),
        summary_total_arrivals=summary.total_arrivals,
        summary_previous_year_arrivals=summary.previous_year_arrivals,
        summary_yoy_change_pct=summary.yoy_change_pct,
        source_file=partition.source_file,
        source_page=report.national.source.page,
        summary_source_page=source.page if source else None,
    )


def retry_permission(operation: Callable[[], None]) -> None:
    """Retry a short-lived file sharing failure, then surface a persistent one."""
    for delay in PUBLISH_RETRY_DELAYS:
        try:
            operation()
        except PermissionError:
            sleep(delay)
        else:
            return
    operation()


def invalidate_snapshot(directory: Path) -> None:
    """Remove the completion marker before replacing any data files."""
    marker = directory / QUALITY_MARKER
    retry_permission(lambda: marker.unlink(missing_ok=True))


def cleanup_files(paths: Iterable[Path]) -> None:
    """Remove only files owned by this operation and log cleanup failures."""
    for path in paths:
        try:
            retry_permission(lambda: path.unlink(missing_ok=True))
        except OSError as exc:
            log_event(logging.WARNING, "tourism_cleanup_failed", path=str(path), error=str(exc))


def cleanup_quarantine(directory: Path) -> None:
    """Clear an obsolete quarantine snapshot after a successful publication."""
    try:
        invalidate_snapshot(directory)
        cleanup_files(directory / name for name in (COUNTRY_CSV, SUMMARY_CSV))
        if directory.is_dir() and not any(directory.iterdir()):
            retry_permission(directory.rmdir)
    except OSError as exc:
        log_event(logging.WARNING, "tourism_cleanup_failed", path=str(directory), error=str(exc))


def write_snapshot(destination: Path, report: Report, quality: Quality) -> None:
    """Stage and verify each file, then commit the quality report last."""
    partition = quality.partition
    summary = summary_record(report, partition)
    result = dict(
        year=partition.year,
        month=partition.month,
        status=quality.status,
        source_file=partition.source_file,
        country_table_pages=report.country_pages,
        detailed_record_count=len(report.details),
        monthly_summary=summary,
        checks={
            rule: {str(severity): statuses[severity] for severity in Severity}
            for rule, statuses in sorted(quality.checks.items())
        },
        issues=quality.issues,
    )
    retry_permission(lambda: destination.mkdir(parents=True, exist_ok=True))
    staged: dict[str, Path] = {}
    csv_files = (
        (COUNTRY_CSV, COUNTRY_FIELDS, [country_record(row, partition) for row in report.details]),
        (SUMMARY_CSV, SUMMARY_FIELDS, [summary] if summary is not None else []),
    )
    try:
        for filename, columns, rows in csv_files:
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=destination,
                prefix=STAGING_PREFIX,
                suffix=".tmp",
                delete=False,
            ) as stream:
                staged[filename] = Path(stream.name)
                writer = csv.DictWriter(stream, columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
            with staged[filename].open(encoding="utf-8", newline="") as stream:
                reader = csv.reader(stream, strict=True)
                header = next(reader, None)
                records = list(reader)
            expected = [["" if row[name] is None else str(row[name]) for name in columns] for row in rows]
            if header != list(columns) or records != expected:
                raise ValueError(f"invalid staged {filename}")

        encoded = json.dumps(result, indent=2, ensure_ascii=False, default=float) + "\n"
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=destination,
            prefix=STAGING_PREFIX,
            suffix=".tmp",
            delete=False,
        ) as stream:
            staged[QUALITY_MARKER] = Path(stream.name)
            stream.write(encoded)
        if json.loads(staged[QUALITY_MARKER].read_text(encoding="utf-8")) != json.loads(encoded):
            raise ValueError(f"invalid staged {QUALITY_MARKER}")

        invalidate_snapshot(destination)
        for filename in (COUNTRY_CSV, SUMMARY_CSV, QUALITY_MARKER):
            retry_permission(lambda: os.replace(staged[filename], destination / filename))
    finally:
        cleanup_files(staged.values())


@contextmanager
def partition_lock(path: Path) -> Iterator[None]:
    """Hold a cross-process lock that the OS releases if the extractor exits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def log_event(level: int, event: str, **fields: object) -> None:
    """Emit a single structured JSON log entry to standard error."""
    LOGGER.log(
        level,
        "%s",
        json.dumps(
            dict(
                timestamp=datetime.now(timezone.utc).isoformat(),
                level=logging.getLevelName(level),
                event=event,
                **fields,
            )
        ),
    )


def process_partition(partition: Partition, output: Path) -> Severity:
    """Invalidate old outputs, then publish or quarantine the freshly checked report."""
    destination = output / partition.relative_path
    quarantine = output / "quarantine" / partition.relative_path
    quality = Quality(partition)
    report = Report()
    with partition_lock(destination.parent / f".{destination.name}.lock"):
        invalidate_snapshot(destination)
        for directory in (destination, quarantine):
            cleanup_files(directory.glob(f"{STAGING_PREFIX}*.tmp"))
        try:
            report = extract_report(quality)
            validate_report(report, quality)
            if quality.status != Severity.ERROR:
                write_snapshot(destination, report, quality)
        except Exception as exc:
            quality.record(
                "partition_processing",
                False,
                Severity.ERROR,
                {"type": type(exc).__name__, "message": str(exc)},
                "readable report and writable output",
            )
        if quality.status == Severity.ERROR:
            write_snapshot(quarantine, report, quality)
        else:
            cleanup_quarantine(quarantine)
    summary = summary_record(report, partition) or {}
    log_event(
        {Severity.PASS: logging.INFO, Severity.WARNING: logging.WARNING, Severity.ERROR: logging.ERROR}[
            quality.status
        ],
        "tourism_partition",
        year=partition.year,
        month=partition.month,
        status=quality.status,
        detail_records=len(report.details),
        total_arrivals=summary.get("total_arrivals"),
        previous_year_arrivals=summary.get("previous_year_arrivals"),
        warnings=sum(issue["severity"] == Severity.WARNING for issue in quality.issues),
        errors=sum(issue["severity"] == Severity.ERROR for issue in quality.issues),
        output=str(quarantine if quality.status == Severity.ERROR else destination),
    )
    return quality.status


def discover_reports(root: Path, year: int, month: int | None, output: Path) -> list[Partition]:
    """Discover canonical partitions; an explicitly requested report may be missing."""
    year_dir = root / f"year={year:04d}"
    published_year = output / year_dir.name
    months = (
        [month]
        if month is not None
        else [
            index
            for index in range(1, 13)
            if any((directory / f"month={index:02d}").is_dir() for directory in (year_dir, published_year))
        ]
    )
    return [Partition(year, index, year_dir / f"month={index:02d}" / "arrivals.pdf") for index in months]


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested partitions and return a failing exit code for any error."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", required=True, type=int, help="reporting year (YYYY)")
    parser.add_argument("--month", type=int, choices=range(1, 13), help="optional reporting month (MM)")
    parser.add_argument(
        "--raw-dir", type=Path, default=RAW_DIR, help="root containing the original partitioned PDFs"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        metavar="PATH",
        help=f"output directory (default: {DEFAULT_TOURISM_OUTPUT_DIR.as_posix()})",
    )
    args = parser.parse_args(argv)
    if not 1000 <= args.year <= 9999:
        parser.error("--year must be a four-digit year")
    output_dir = resolve_tourism_output_dir(args.output_dir)
    if any(
        Path(os.path.abspath(path)).is_relative_to(LEGACY_TOURISM_DIR) for path in (args.raw_dir, output_dir)
    ):
        parser.error("use a report and output root outside the legacy processed tourism directory")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    partitions = discover_reports(args.raw_dir.absolute(), args.year, args.month, output_dir)
    if not partitions:
        log_event(logging.ERROR, "tourism_reports_not_found", year=args.year, path=str(args.raw_dir))
        return 1
    failed = False
    for partition in partitions:
        try:
            status = process_partition(partition, output_dir)
        except OSError as exc:
            log_event(
                logging.ERROR,
                "tourism_partition_io_error",
                year=partition.year,
                month=partition.month,
                error=str(exc),
            )
            failed = True
        else:
            failed |= status == Severity.ERROR
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
