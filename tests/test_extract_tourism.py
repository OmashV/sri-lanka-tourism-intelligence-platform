"""Unit and source-PDF integration tests for SLTDA tourism ingestion."""

import csv
import json
import os
from dataclasses import replace
from decimal import Decimal
from functools import cache
from pathlib import Path
from unittest.mock import Mock

import pytest
from pdfplumber.page import Page
from pdfplumber.table import Table

from src.ingestion import extract_tourism as tourism
from src.ingestion import tourism_paths


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,234", 1234),
        (" 1 , 234 ", 1234),
        ("00", 0),
        ("01", 1),
        ("", None),
        ("—", None),
        ("-12", -12),
    ],
)
def test_parse_count(text, expected):
    assert tourism.parse_count(text) == expected


@pytest.mark.parametrize("text", ["12 34", "1,234 56", "1 0", "1,23", "19.2"])
def test_counts_reject_ambiguous_or_invalid_numeric_text(text):
    with pytest.raises(ValueError):
        tourism.parse_count(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(14.6)", Decimal("-14.6")),
        ("(6. 20%)", Decimal("-6.20")),
        ("+3.25 %", Decimal("3.25")),
        ("0.0", Decimal("0.0")),
        ("_", None),
        ("", None),
    ],
)
def test_parse_percentage(text, expected):
    assert tourism.parse_percentage(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("N orther Europe", "Northern Europe"),
        ("Rus sian\nFederation", "Russia"),
        ("ASIA &\nPACIFIC", "Asia & Pacific"),
        ("Central/Eastern\nEurope", "Central/Eastern Europe"),
        ("United A rab\nEmirates", "United Arab Emirates"),
        ("New Market", "New Market"),
    ],
)
def test_fragmented_labels(text, expected):
    assert tourism.normalize_label(text) == expected


def glyph(text: str, x: float, y: float, size: float = 8) -> dict:
    return dict(
        text=text,
        x0=x,
        x1=x + 4,
        top=y,
        bottom=y + size,
        doctop=y,
        upright=True,
        width=4,
        height=size,
        size=size,
    )


def test_merged_physical_numeric_cell_uses_logical_positions():
    page = Mock(spec=Page, page_number=3)
    page.chars = [glyph(c, 5 + 4 * i, 20) for i, c in enumerate("Canada")]
    page.chars += [glyph("1", 45, 20), glyph("5", 49, 20), glyph("0", 56, 20), glyph("0", 56, 27, size=1)]
    table = Mock(spec=Table, bbox=(0, 0, 90, 33))
    rows = [[((0, 18, 40, 33), "Canada"), ((40, 18, 66, 33), "15 0"), ((66, 18, 90, 33), "15")]]
    layout = tourism.Layout((0, 40, 55, 66, 90), 18)
    [row] = tourism.normalize_grid(page, table, rows, layout)
    assert row == tourism.CellRow("Canada", ("15", "0", "15"), 3, 18)


@pytest.mark.parametrize(("second_line", "expected"), [("15", "15"), ("51", "15\n51")])
def test_repeated_numeric_layer_is_deduplicated_only_when_identical(second_line, expected):
    page = Mock(spec=Page)
    page.chars = [
        glyph(c, 5 + 4 * index, y)
        for value, y in [("15", 10), (second_line, 17)]
        for index, c in enumerate(value)
    ]
    assert tourism.read_box(page, (0, 0, 40, 30), numeric=True) == expected


@pytest.fixture
def quality() -> tourism.Quality:
    return tourism.Quality(tourism.Partition(2025, 1, Path("arrivals.pdf")))


def test_hierarchy_spans_pages_and_resets_at_next_region(quality):
    hierarchy = tourism.Hierarchy()
    values = ("17", "0", "17", "20", "(15.0)")
    rows = [
        hierarchy.add(tourism.CellRow(label, values, page, 10), quality)
        for label, page in [
            ("EUROPE", 15),
            ("Norther Europe", 15),
            ("Others", 16),
            ("MIDDLE EAST", 16),
            ("Egypt", 16),
            ("TOTAL", 17),
        ]
    ]
    assert rows[2].key == ("Europe", "Northern Europe", "Others")
    assert rows[4].key == ("Middle East", None, "Egypt")
    assert rows[5].kind == "national"
    assert rows[2].metrics.ytd_arrivals == 17
    assert rows[2].metrics.previous_year_ytd_arrivals == 20
    assert rows[2].metrics.ytd_change_pct == Decimal("-15.0")


def sample_report(quality: tourism.Quality) -> tourism.Report:
    hierarchy = tourism.Hierarchy()
    values = ("8", "2", "10", "8", "25.0")
    region, detail, national = [
        hierarchy.add(tourism.CellRow(label, values, 5, 100), quality)
        for label in ("Middle East", "Egypt", "Total")
    ]
    summary = tourism.CellRow("January", ("8", "10", "25.0"), 2, 100)
    report = tourism.Report(details=[detail], subtotals=[region], national=national, country_pages=[5])
    tourism.load_summary(("2025", "2024", [summary]), report, quality)
    return report


def test_subtotal_source_disagreement_is_warning_when_critical_checks_pass(quality):
    report = sample_report(quality)
    region = report.subtotals[0]
    report.subtotals[0] = replace(region, metrics=replace(region.metrics, total_arrivals=11))
    tourism.validate_report(report, quality)
    assert quality.status == tourism.Severity.WARNING
    [subtotal_issue] = [i for i in quality.issues if i["rule"] == "region_subtotal"]
    assert subtotal_issue["observed"] == {"total_arrivals": 11}
    assert subtotal_issue["expected"] == {"total_arrivals": 10}
    assert subtotal_issue["source_location"]["page"] == 5
    assert quality.checks["national_detail_monthly"]["PASS"] == 3


def test_duplicate_named_market_is_a_critical_error(quality):
    report = sample_report(quality)
    report.details.append(replace(report.details[0], region="Africa", subregion="North Africa"))
    tourism.validate_report(report, quality)
    assert quality.status == tourism.Severity.ERROR
    assert quality.checks["duplicate_detail"]["ERROR"] == 1
    assert quality.checks["national_detail_monthly"]["ERROR"] == 3


@pytest.mark.parametrize(
    ("air", "rule"), [(None, "required_fields"), (-1, "non_negative_counts"), (9, "detail_air_plus_sea")]
)
def test_invalid_detail_arrivals_are_critical(quality, air, rule):
    report = sample_report(quality)
    [detail] = report.details
    report.details[0] = replace(detail, metrics=replace(detail.metrics, arrivals_by_air=air))
    tourism.validate_report(report, quality)
    assert quality.checks[rule]["ERROR"] == 1


def test_summary_disagreement_is_critical(quality):
    report = sample_report(quality)
    report.summary[1] = replace(report.summary[1], total_arrivals=11)
    tourism.validate_report(report, quality)
    assert quality.checks["national_monthly_summary"]["ERROR"] == 1


def test_failed_rerun_quarantines_and_a_later_success_republishes(workspace_tmp_path, monkeypatch):
    output = workspace_tmp_path / "processed"
    partition = tourism.Partition(2025, 1, workspace_tmp_path / "arrivals.pdf")
    partition.path.write_bytes(b"source PDF fixture")
    good = output / partition.relative_path
    quarantine = output / "quarantine" / partition.relative_path
    monkeypatch.setattr(tourism, "extract_report", sample_report)

    assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
    with (good / "country_arrivals.csv").open(newline="", encoding="utf-8") as stream:
        assert list(csv.DictReader(stream))[0]["country"] == "Egypt"
    assert {f.name for f in good.iterdir()} == {
        "country_arrivals.csv",
        "monthly_summary.csv",
        "data_quality_report.json",
    }
    previous_csv = (good / tourism.COUNTRY_CSV).read_bytes()
    marker = good / tourism.QUALITY_MARKER

    def unreadable(_quality):
        assert not marker.exists()
        raise ValueError("unreadable PDF")

    monkeypatch.setattr(tourism, "extract_report", unreadable)
    assert tourism.process_partition(partition, output) == tourism.Severity.ERROR
    assert not marker.exists()
    assert (good / tourism.COUNTRY_CSV).read_bytes() == previous_csv
    error = json.loads((quarantine / "data_quality_report.json").read_text(encoding="utf-8"))
    assert error["issues"][0]["rule"] == "partition_processing"
    assert error["status"] == "ERROR"
    assert partition.path.read_bytes() == b"source PDF fixture"

    monkeypatch.setattr(tourism, "extract_report", sample_report)
    assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
    assert good.is_dir() and not quarantine.exists()


def test_reruns_replace_files_in_an_existing_partition_with_an_open_child(workspace_tmp_path, monkeypatch):
    output = workspace_tmp_path / "processed"
    partition = tourism.Partition(2025, 1, workspace_tmp_path / "arrivals.pdf")
    destination = output / partition.relative_path
    monkeypatch.setattr(tourism, "extract_report", sample_report)
    assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
    previous = {file.name: file.read_bytes() for file in destination.iterdir()}
    sidecar = destination / "notes.txt"
    sidecar.write_text("Keep this file", encoding="utf-8")
    abandoned = destination / f"{tourism.STAGING_PREFIX}abandoned.tmp"
    abandoned.touch()
    replace_file = tourism.os.replace
    order = []

    def observe_replacement(source, target):
        assert source.parent == target.parent == destination
        assert source.is_file()
        assert not (destination / tourism.QUALITY_MARKER).exists()
        order.append(target.name)
        replace_file(source, target)

    monkeypatch.setattr(tourism.os, "replace", observe_replacement)
    with sidecar.open(encoding="utf-8") as open_child:
        assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
        assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
        assert open_child.read() == "Keep this file"

    assert order == [tourism.COUNTRY_CSV, tourism.SUMMARY_CSV, tourism.QUALITY_MARKER] * 2
    assert {name: (destination / name).read_bytes() for name in previous} == previous
    assert {file.name for file in destination.iterdir()} == previous.keys() | {sidecar.name}


@pytest.mark.parametrize("interrupted_at", [tourism.SUMMARY_CSV, tourism.QUALITY_MARKER])
def test_interrupted_replacement_leaves_no_completion_marker(workspace_tmp_path, monkeypatch, interrupted_at):
    output = workspace_tmp_path / "processed"
    partition = tourism.Partition(2025, 1, workspace_tmp_path / "arrivals.pdf")
    destination = output / partition.relative_path
    monkeypatch.setattr(tourism, "extract_report", sample_report)
    assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
    replace_file = tourism.os.replace
    completed = []

    def interrupt(source, target):
        if target.name == interrupted_at:
            raise KeyboardInterrupt
        replace_file(source, target)
        completed.append(target.name)

    with monkeypatch.context() as patch:
        patch.setattr(tourism.os, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            tourism.process_partition(partition, output)
    assert tourism.COUNTRY_CSV in completed
    assert not (destination / tourism.QUALITY_MARKER).exists()
    assert not list(destination.glob("*.tmp"))

    assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
    assert (destination / tourism.QUALITY_MARKER).is_file()


@pytest.mark.parametrize("transient", [True, False])
def test_publish_retries_permission_errors_and_quarantines_persistent_failures(
    workspace_tmp_path, monkeypatch, transient
):
    output = workspace_tmp_path / "processed"
    partition = tourism.Partition(2025, 1, workspace_tmp_path / "arrivals.pdf")
    destination = output / partition.relative_path
    blocked_file = destination / tourism.COUNTRY_CSV
    monkeypatch.setattr(tourism, "extract_report", sample_report)
    assert tourism.process_partition(partition, output) == tourism.Severity.WARNING
    previous = blocked_file.read_bytes()
    replace_file = tourism.os.replace
    attempts = []
    delays = []

    def blocked(source, target):
        if target == blocked_file:
            attempts.append(target)
            if not transient or len(attempts) < 3:
                raise PermissionError("simulated sharing violation")
        replace_file(source, target)

    monkeypatch.setattr(tourism.os, "replace", blocked)
    monkeypatch.setattr(tourism, "sleep", delays.append)
    severity = tourism.process_partition(partition, output)
    assert blocked_file.read_bytes() == previous
    assert not list(destination.glob("*.tmp"))
    if transient:
        assert severity == tourism.Severity.WARNING
        assert (destination / tourism.QUALITY_MARKER).is_file()
        assert len(attempts) == 3
        assert delays == list(tourism.PUBLISH_RETRY_DELAYS[:2])
    else:
        assert severity == tourism.Severity.ERROR
        assert not (destination / tourism.QUALITY_MARKER).exists()
        marker = output / "quarantine" / partition.relative_path / tourism.QUALITY_MARKER
        result = json.loads(marker.read_text(encoding="utf-8"))
        assert result["status"] == "ERROR"
        assert any(issue["rule"] == "partition_processing" for issue in result["issues"])
        assert len(attempts) == len(tourism.PUBLISH_RETRY_DELAYS) + 1
        assert delays == list(tourism.PUBLISH_RETRY_DELAYS)


def test_invalid_staged_csv_cannot_replace_any_published_file(workspace_tmp_path, monkeypatch, quality):
    destination = workspace_tmp_path / "month=01"
    report = sample_report(quality)
    tourism.validate_report(report, quality)
    tourism.write_snapshot(destination, report, quality)
    previous = {file.name: file.read_bytes() for file in destination.iterdir()}
    write_rows = csv.DictWriter.writerows

    def corrupt_summary(writer, rows):
        if writer.fieldnames == tourism.SUMMARY_FIELDS:
            rows = [dict(row, total_arrivals=999) for row in rows]
        return write_rows(writer, rows)

    monkeypatch.setattr(csv.DictWriter, "writerows", corrupt_summary)
    with pytest.raises(ValueError, match="invalid staged monthly_summary.csv"):
        tourism.write_snapshot(destination, report, quality)
    assert {file.name: file.read_bytes() for file in destination.iterdir()} == previous


def test_cli_continues_when_one_partition_fails(workspace_tmp_path, monkeypatch):
    raw = workspace_tmp_path / "raw"
    output = workspace_tmp_path / "processed"
    monkeypatch.setattr(tourism, "RAW_DIR", raw)
    monkeypatch.setattr(tourism_paths, "PROJECT_ROOT", workspace_tmp_path)
    months = (1, 2)
    for month in months:
        root = output if month == 1 else raw
        (root / f"year=2025/month={month:02d}").mkdir(parents=True)
    process = Mock(side_effect=[tourism.Severity.ERROR, tourism.Severity.PASS])
    monkeypatch.setattr(tourism, "process_partition", process)

    assert tourism.main(["--year", "2025", "--output-dir", str(output)]) == 1
    assert [call.args[0].month for call in process.call_args_list] == list(months)
    assert all(call.args[1] == output for call in process.call_args_list)


@pytest.mark.parametrize("override", [None, "relative", "absolute"])
def test_cli_publishes_under_the_configured_output_dir(workspace_tmp_path, monkeypatch, override):
    project = workspace_tmp_path / "project"
    working = workspace_tmp_path / "working"
    working.mkdir()
    monkeypatch.chdir(working)
    monkeypatch.setattr(tourism_paths, "PROJECT_ROOT", project)
    monkeypatch.setattr(tourism, "RAW_DIR", project / "raw")
    monkeypatch.setattr(tourism, "extract_report", sample_report)
    default_output = project / "data" / "processed" / "tourism_v2"
    args = ["--year", "2025", "--month", "01"]
    output = default_output
    if override is not None:
        output = working / "custom tourism"
        cli_path = output.name if override == "relative" else str(output)
        args += ["--output-dir", cli_path]
        assert tourism_paths.resolve_tourism_output_dir(cli_path) == output

    assert tourism.main(args) == 0
    marker = output / "year=2025" / "month=01" / tourism.QUALITY_MARKER
    assert json.loads(marker.read_text(encoding="utf-8"))["status"] == "WARNING"
    if override is not None:
        assert not default_output.exists()


def test_heading_index_closes_pdfium_handles_without_native_context_managers(monkeypatch):
    text_page = Mock(spec=["close", "get_text_bounded"])
    text_page.get_text_bounded.return_value = "Summary\nTourist arrivals\n"
    page = Mock(spec=["close", "get_textpage"])
    page.get_textpage.return_value = text_page

    class Document:
        close = Mock()

        def __iter__(self):
            return iter([page])

    document = Document()
    monkeypatch.setattr(tourism.pypdfium2, "PdfDocument", Mock(return_value=document))

    assert tourism.heading_index(Path("arrivals.pdf")) == {1: ["summary", "touristarrivals"]}
    text_page.close.assert_called_once_with()
    page.close.assert_called_once_with()
    document.close.assert_called_once_with()


@pytest.fixture
def summary_pdf(workspace_tmp_path):
    """Write a tiny PDF with a ruled table and standard Helvetica text."""
    commands = ["0.5 w"]
    for y in (650, 625, 600):
        commands.append(f"50 {y} m 450 {y} l S")
    for x in (50, 150, 250, 350, 450):
        commands.append(f"{x} 600 m {x} 650 l S")
    labels = [(55, 720, "Monthly Tourist Arrivals Report January 2025"), (55, 690, "Summary")]
    for y, row in (
        (634, ("Month", "2024", "2025", "Change %")),
        (609, ("January", "1,000", "1,200", "20.0")),
    ):
        labels.extend((55 + 100 * column, y, value) for column, value in enumerate(row))
    for x, y, value in labels:
        commands.append(f"BT /F1 10 Tf {x} {y} Td ({value}) Tj ET")
    stream = "\n".join(commands).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 780] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    path = workspace_tmp_path / "arrivals.pdf"
    path.write_bytes(pdf)
    return path


def test_extracts_summary_from_pdf_and_rejects_incomplete_report(summary_pdf):
    headings = tourism.heading_index(summary_pdf)
    assert tourism.has_summary_heading(headings[1])
    assert tourism.running_periods(headings[1]) == {"january2025"}
    quality = tourism.Quality(tourism.Partition(2025, 1, summary_pdf))
    report = tourism.extract_report(quality)
    assert report.summary[1].total_arrivals == 1200
    assert report.summary[1].previous_year_arrivals == 1000
    assert report.summary[1].yoy_change_pct == Decimal("20.0")
    assert report.summary_rows[1].page == 1
    assert quality.checks["reporting_period"]["PASS"] == 1
    tourism.validate_report(report, quality)
    assert quality.status == tourism.Severity.ERROR
    assert quality.checks["required_fields"]["ERROR"] == 1


REFERENCE = [
    (1, 252761, 208253, 15),
    (2, 240217, 218350, 17),
    (3, 229298, 209181, 15),
    (4, 174608, 148867, 14),
    (5, 132919, 112128, 14),
    (6, 138241, 113470, 17),
    (7, 200244, 187810, 16),
    (8, 198235, 164609, 17),
    (9, 158971, 122140, 17),
    (10, 165193, 135907, 18),
    (11, 212906, 184158, 18),
    (12, 258928, 248592, 18),
]


@pytest.fixture(scope="session")
def original_pdf_root() -> tuple[Path, bool]:
    configured = os.getenv("TOURISM_TEST_PDF_ROOT")
    root = Path(os.path.abspath(configured)) if configured else tourism.RAW_DIR
    if root.is_relative_to(tourism_paths.LEGACY_TOURISM_DIR):
        pytest.fail("Use a raw report root outside the legacy processed tourism directory.")
    return root, bool(configured)


def pdf_partition(month: int, source: tuple[Path, bool]) -> tourism.Partition:
    root, required = source
    output = tourism_paths.resolve_tourism_output_dir()
    partition = tourism.discover_reports(root, 2025, month, output)[0]
    if not partition.path.is_file():
        if required:
            pytest.fail(f"Missing original SLTDA PDF at {partition.path}")
        pytest.skip(f"original SLTDA PDF unavailable for 2025-{month:02d}")
    return partition


@cache
def validated_pdf(month: int, source: tuple[Path, bool]) -> tuple[tourism.Report, tourism.Quality]:
    quality = tourism.Quality(pdf_partition(month, source))
    report = tourism.extract_report(quality)
    tourism.validate_report(report, quality)
    return report, quality


@pytest.mark.pdf_integration
@pytest.mark.parametrize(("month", "current", "previous", "first_page"), REFERENCE)
def test_real_monthly_reports(month, current, previous, first_page, original_pdf_root):
    report, quality = validated_pdf(month, original_pdf_root)
    assert quality.status != tourism.Severity.ERROR, quality.issues
    assert report.country_pages == list(range(first_page, first_page + 3))
    assert report.national is not None
    assert report.national.metrics.total_arrivals == current
    assert report.national.metrics.previous_year_arrivals == previous
    assert report.summary[month].total_arrivals == current
    assert report.summary[month].previous_year_arrivals == previous
    assert sum(row.metrics.total_arrivals for row in report.details) == current
    assert quality.checks["detail_air_plus_sea"]["PASS"] == len(report.details)
    assert quality.checks["top_ten_counts"]["PASS"] > 0
    assert "Others" in {row.name for row in report.details}
    assert {r.name for r in report.details}.isdisjoint({"Total", *tourism.REGIONS})


@pytest.mark.pdf_integration
def test_annual_totals_and_published_source_warnings(original_pdf_root):
    for month, *_ in REFERENCE:
        pdf_partition(month, original_pdf_root)
    reports = [validated_pdf(month, original_pdf_root)[0] for month, *_ in REFERENCE]
    assert sum(report.national.metrics.total_arrivals for report in reports) == 2362521
    assert sum(report.national.metrics.previous_year_arrivals for report in reports) == 2053465
    july = reports[6]
    july_subtotal = next(row for row in july.subtotals if row.name == "Central/Eastern Europe")
    assert july_subtotal.metrics.previous_year_arrivals == 10056
    for month, label, air, sea, total in (
        (5, "Europe", 37991, 2116, 40108),
        (10, "South America", 402, 0, 287),
    ):
        report, quality = validated_pdf(month, original_pdf_root)
        subtotal = next(row.metrics for row in report.subtotals if row.name == label)
        assert (subtotal.arrivals_by_air, subtotal.arrivals_by_sea, subtotal.total_arrivals) == (
            air,
            sea,
            total,
        )
        assert any(
            issue["severity"] == "WARNING"
            and issue["rule"].endswith("_air_plus_sea")
            and issue["observed"] == {"total_arrivals": total}
            for issue in quality.issues
        )
    _, may = validated_pdf(5, original_pdf_root)
    assert any(
        issue["rule"] == "national_ytd_from_months"
        and issue["severity"] == "WARNING"
        and issue["observed"] == {"previous_year_ytd_arrivals": 896799}
        and issue["expected"] == {"previous_year_ytd_arrivals": 896779}
        for issue in may.issues
    )


@pytest.mark.pdf_integration
def test_wrong_partition_period_is_critical_but_stray_running_header_is_a_warning(original_pdf_root):
    april = pdf_partition(4, original_pdf_root)
    _, april_quality = validated_pdf(4, original_pdf_root)
    assert any(
        issue["rule"] == "running_header_period"
        and issue["severity"] == "WARNING"
        and issue["source_location"]["page"] == 10
        for issue in april_quality.issues
    )

    wrong_month = tourism.Quality(replace(april, month=5))
    report = tourism.extract_report(wrong_month)
    tourism.validate_report(report, wrong_month)
    assert wrong_month.status == tourism.Severity.ERROR
    assert wrong_month.checks["reporting_period"]["ERROR"] == 1
    assert wrong_month.checks["country_table_reporting_period"]["ERROR"] == 3
