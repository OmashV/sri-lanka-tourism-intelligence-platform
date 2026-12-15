"""Test synthetic booking generation with temporary tourism partitions."""

import csv
import json
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.ingestion import generate_bookings as bookings


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def tourism_root(workspace_tmp_path: Path) -> Path:
    root = workspace_tmp_path / "tourism_v2"
    for month in range(1, 13):
        partition = root / "year=2025" / f"month={month:02d}"
        partition.mkdir(parents=True)
        base = {
            "year": 2025,
            "month": month,
            "arrivals_by_sea": 0,
            "region": "Asia & Pacific",
            "subregion": "South Asia",
            "ytd_arrivals": 100_000 - 99 * month,
            "yoy_change_pct": -500,
        }
        distribution = [
            ("India", "South Asia", 100 * month),
            ("China", "North East Asia", 70),
            ("Others", "South Asia", 20),
            ("Others", "North East Asia", 10),
        ]
        rows = [
            dict(
                base,
                country=country,
                total_arrivals=arrivals,
                arrivals_by_air=arrivals,
                subregion=subregion,
                is_other=str(country == "Others").lower(),
            )
            for country, subregion, arrivals in distribution
        ]
        summary = dict(
            year=2025,
            month=month,
            total_arrivals=100 * (month + 1),
            summary_total_arrivals=100 * (month + 1),
            ytd_arrivals=100_000 - 99 * month,
        )
        checks = {
            name: dict(PASS=4, WARNING=0, ERROR=0)
            for name in (
                "duplicate_detail",
                "detail_air_plus_sea",
                "national_detail_monthly",
                "national_monthly_summary",
            )
        }
        issues = []
        if month == 1:
            issues = [{"severity": "WARNING", "rule": "published_percentage"}]
            checks["published_percentage"] = dict(PASS=0, WARNING=1, ERROR=0)
        report = dict(
            year=2025,
            month=month,
            status="WARNING" if issues else "PASS",
            detailed_record_count=len(rows),
            monthly_summary=summary,
            checks=checks,
            issues=issues,
        )
        write_csv(partition / "country_arrivals.csv", rows)
        write_csv(partition / "monthly_summary.csv", [summary])
        (partition / "data_quality_report.json").write_text(json.dumps(report), encoding="utf-8")
    return root


def cli_arguments(tourism_root: Path, output: Path, *options: str) -> list[str]:
    return ["--tourism-dir", str(tourism_root), "--output-dir", str(output), *options]


def read_dataset(root: Path) -> tuple[list[dict[str, str]], dict]:
    year = root / "year=2025"
    results = []
    for month in range(1, 13):
        with (year / f"month={month:02d}" / "bookings.csv").open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            assert tuple(reader.fieldnames) == bookings.BOOKING_FIELDS
            rows = list(reader)
            assert all(date.fromisoformat(row["check_in_date"]).month == month for row in rows)
            results.extend(rows)
    return results, json.loads((year / "dataset_metadata.json").read_text(encoding="utf-8"))


def snapshot(root: Path) -> dict[Path, bytes]:
    return {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.suffix in {".csv", ".json"}
    }


def test_default_dataset_count_unique_ids_and_monthly_demand(tourism_root, workspace_tmp_path):
    output = workspace_tmp_path / "bookings"
    original = snapshot(tourism_root)
    assert bookings.main(cli_arguments(tourism_root, output)) == 0
    rows, metadata = read_dataset(output)
    assert len(rows) == len({r["booking_id"] for r in rows}) == metadata["record_count"] == 10_000
    assert metadata["seed"] == 42 and metadata["is_synthetic"] is True
    assert set(r["is_synthetic"].casefold() for r in rows) == {"true"}
    assert snapshot(tourism_root) == original
    monthly = Counter(date.fromisoformat(row["check_in_date"]).month for row in rows)
    for m in range(1, 13):
        expected = 10_000 * (m + 1) / sum(range(2, 14))
        assert abs(monthly[m] - expected) < 1
        assert metadata["monthly"][m - 1]["bookings"] == monthly[m]
    assert metadata["monthly"][0]["quality_status"] == "WARNING"
    assert metadata["monthly"][0]["unspecified_arrivals"] == 30
    assert "Unspecified" in {row["country"] for row in rows}
    assert "Others" not in {row["country"] for row in rows}
    january = [r for r in rows if r["check_in_date"].startswith("2025-01")]
    december = [r for r in rows if r["check_in_date"].startswith("2025-12")]
    assert abs(sum(r["country"] == "India" for r in january) / len(january) - 0.50) < 0.09
    assert abs(sum(r["country"] == "India" for r in december) / len(december) - 12 / 13) < 0.05

    configured = {entry["name"] for entry in json.loads(bookings.LOCATIONS_FILE.read_text(encoding="utf-8"))}
    hotels = {entry["hotel_id"]: entry["destination"] for entry in metadata["hotels"]}
    assert len(hotels) == len(metadata["hotels"]) == 25
    assert Counter(hotels.values()) == {destination: 5 for destination in configured}
    assert {r["hotel_id"] for r in rows} == hotels.keys()
    assert all(hotels[r["hotel_id"]] == r["destination"] for r in rows)


def test_dates_amounts_and_statuses_follow_business_rules(tourism_root, workspace_tmp_path):
    output = workspace_tmp_path / "bookings"
    reference = date(2025, 7, 1)
    assert (
        bookings.main(
            cli_arguments(
                tourism_root, output, "--records", "3000", "--reference-date", reference.isoformat()
            )
        )
        == 0
    )
    rows, metadata = read_dataset(output)
    assert metadata["reference_date"] == reference.isoformat()
    expected_payments = {
        "scheduled": "not_due",
        "confirmed": "pending",
        "checked_in": "paid",
        "completed": "paid",
        "cancelled": "not_charged",
        "no_show": "not_charged",
    }
    for row in rows:
        booked, check_in, check_out = (
            date.fromisoformat(row[k])
            for k in (
                "booking_date",
                "check_in_date",
                "check_out_date",
            )
        )
        nights, room_count, guests = (int(row[k]) for k in ("nights", "rooms", "guests"))
        rate = Decimal(row["nightly_rate_usd"])
        assert check_in.year == 2025 and booked <= check_in < check_out
        assert nights == (check_out - check_in).days
        assert nights > 0 and room_count > 0 and room_count <= guests <= room_count * 3 and rate > 0
        assert Decimal(row["total_amount_usd"]) == rate * nights * room_count
        status = row["booking_status"]
        assert row["payment_status"] == expected_payments[status]
        assert (status == "scheduled") == (booked > reference)
        if status == "confirmed":
            assert check_in > reference
        if status == "completed":
            assert check_out <= reference
        if status == "checked_in":
            assert check_in <= reference < check_out
        if status == "no_show":
            assert check_in <= reference
    assert set(expected_payments) == {row["booking_status"] for row in rows}


def test_configurable_destination_room_and_price_assumptions(tourism_root, workspace_tmp_path):
    config = json.loads(bookings.CONFIG_FILE.read_text(encoding="utf-8"))
    config["destinations"]["colombo"]["price_multiplier"] = 1.25
    config["room_types"] = {"deluxe": {"weight": 1, "base_rate_usd": 80}}
    config["pricing"] = {"minimum_rate_multiplier": 1, "maximum_rate_multiplier": 1}
    settings = workspace_tmp_path / "custom.json"
    settings.write_text(json.dumps(config), encoding="utf-8")
    output = workspace_tmp_path / "bookings"
    assert (
        bookings.main(cli_arguments(tourism_root, output, "--records", "400", "--config", str(settings))) == 0
    )
    rows, metadata = read_dataset(output)
    assert metadata["simulation_config"] == config
    assert {r["room_type"] for r in rows} == {"deluxe"}
    assert {r["nightly_rate_usd"] for r in rows if r["destination"] == "colombo"} == {"100.00"}


def test_same_seed_reproduces_the_csvs_and_metadata(tourism_root, workspace_tmp_path):
    first = workspace_tmp_path / "first"
    second = workspace_tmp_path / "second"
    for output in (first, second):
        assert bookings.main(cli_arguments(tourism_root, output, "--records", "400", "--seed", "7")) == 0
    assert snapshot(first) == snapshot(second)
    assert bookings.main(cli_arguments(tourism_root, second, "--records", "400", "--seed", "8")) == 0
    assert snapshot(first) != snapshot(second)


@pytest.mark.parametrize(
    "defect",
    [
        "missing",
        "error",
        "critical_check",
        "critical_issue",
        "unreviewed_warning",
        "wrong_period",
        "wrong_total",
        "duplicate",
    ],
)
def test_invalid_tourism_partitions_fail_before_publishing(tourism_root, workspace_tmp_path, caplog, defect):
    directory = tourism_root / "year=2025" / "month=02"
    marker = directory / "data_quality_report.json"
    quality = json.loads(marker.read_text(encoding="utf-8"))
    if defect == "missing":
        (directory / "country_arrivals.csv").unlink()
    elif defect == "error":
        quality["status"] = "ERROR"
    elif defect == "critical_check":
        quality["checks"]["detail_air_plus_sea"]["ERROR"] = 1
    elif defect == "critical_issue":
        quality["issues"] = [{"severity": "ERROR"}]
    elif defect == "unreviewed_warning":
        quality["status"] = "WARNING"
        quality["issues"] = [{"severity": "WARNING"}]
        quality["checks"]["published_percentage"] = dict(PASS=0, WARNING=1, ERROR=0)
    elif defect == "wrong_period":
        quality["month"] = 3
    elif defect == "wrong_total":
        quality["monthly_summary"]["total_arrivals"] += 1
    else:
        path = directory / "country_arrivals.csv"
        lines = path.read_text(encoding="utf-8").splitlines()
        lines[2] = lines[1]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    marker.write_text(json.dumps(quality), encoding="utf-8")
    output = workspace_tmp_path / "bookings"
    assert bookings.main(cli_arguments(tourism_root, output)) == 1
    assert not output.exists()
    assert "invalid tourism partition" in caplog.text and "month=02" in caplog.text


def test_reruns_replace_exactly_and_a_smaller_rerun_clears_old_rows(tourism_root, workspace_tmp_path):
    output = workspace_tmp_path / "bookings"
    args = cli_arguments(tourism_root, output, "--records", "600")
    assert bookings.main(args) == 0
    original = snapshot(output)
    assert bookings.main(args) == 0
    assert snapshot(output) == original
    assert bookings.main(cli_arguments(tourism_root, output, "--records", "1")) == 0
    rows, metadata = read_dataset(output)
    assert len(rows) == metadata["record_count"] == 1
    assert len(snapshot(output)) == 13
    assert not list(output.rglob("*.tmp"))


def test_failed_publication_leaves_no_completion_marker(tourism_root, workspace_tmp_path, monkeypatch):
    output = workspace_tmp_path / "bookings"
    args = cli_arguments(tourism_root, output, "--records", "60")
    assert bookings.main(args) == 0
    replace = bookings.os.replace

    def interrupt(source, target):
        if target.parent.name == "month=02":
            raise OSError("simulated replacement failure")
        replace(source, target)

    monkeypatch.setattr(bookings.os, "replace", interrupt)
    assert bookings.main(args) == 1
    assert not (output / "year=2025" / "dataset_metadata.json").exists()
    assert not list(output.rglob("*.tmp"))
