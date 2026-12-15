"""Exercise source validation and transactional loader behavior without a live database."""

import csv
import json
import os
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    Uuid,
    create_engine,
    delete,
    event,
    func,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, IntegrityError

from src.database.init_db import initialize
from src.ingestion.extract_tourism import COUNTRY_FIELDS, SUMMARY_FIELDS
from src.ingestion.generate_bookings import BOOKING_FIELDS
from src.loading import audit, load_bookings, load_tourism, load_weather
from src.loading.common import InvalidSource, Job, fingerprint

POSTGRES_TEST_DATABASE = "tourism_dw_test"
POSTGRES_TEST_ROLE = "tourism_dw_test_runner"


def test_migration_ledger_skips_applied_files_and_rejects_edits(workspace_tmp_path):
    version = workspace_tmp_path / "001_example.sql"
    version.write_text("CREATE SCHEMA IF NOT EXISTS staging;\n", encoding="utf-8")
    known = {}
    engine = MagicMock()
    conn = engine.begin.return_value.__enter__.return_value

    def execute(statement, params=None):
        result = MagicMock()
        if str(statement).startswith("SELECT version"):
            result.tuples.return_value.all.return_value = list(known.items())
        if str(statement).startswith("INSERT INTO audit.schema_migrations"):
            known[params["version"]] = params["sha"]
        return result

    conn.execute.side_effect = execute
    assert initialize(engine, workspace_tmp_path) == [version.name]
    assert initialize(engine, workspace_tmp_path) == []
    assert (
        sum(
            call.args[0].startswith("CREATE SCHEMA IF NOT EXISTS staging")
            for call in conn.exec_driver_sql.call_args_list
        )
        == 1
    )
    version.write_text("CREATE SCHEMA IF NOT EXISTS silver;\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Already-applied migration"):
        initialize(engine, workspace_tmp_path)


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(value, ensure_ascii=False, indent=2).encode())


def weather_fixture(root, year=2025, location="fixture_location"):
    path = root / f"location={location}" / f"year={year}" / "month=01" / "weather.json"
    write_json(
        path,
        {
            "timezone": "Asia/Colombo",
            "daily_units": {
                "time": "iso8601",
                "temperature_2m_max": "\u00b0C",
                "temperature_2m_min": "\u00b0C",
                "precipitation_sum": "mm",
            },
            "daily": {
                "time": [f"{year}-01-01", f"{year}-01-02"],
                "temperature_2m_max": [31.25, None],
                "temperature_2m_min": [22.1, 23],
                "precipitation_sum": [None, 0],
            },
        },
    )
    return path


def tourism_fixture(root, year=2025, month=1, *, smaller=False):
    folder = root / f"year={year}" / f"month={month:02d}"
    pdf = "fixture/arrivals.pdf"
    base = dict(
        year=year,
        month=month,
        source_file=pdf,
        source_page=15,
        arrivals_by_air=10,
        arrivals_by_sea=2,
        total_arrivals=12,
        previous_year_arrivals=8,
        previous_year_ytd_arrivals=70,
        ytd_arrivals=150,
        yoy_change_pct="50.125",
        ytd_change_pct="-2.501",
    )
    first = dict(
        base,
        yoy_change_pct="50.125",
        country="Others",
        region="Europe",
        subregion="Northern Europe",
        is_other="true",
        source_country_name="Others",
    )
    rows = [first]
    if not smaller:
        rows.append(dict(first, region="Africa", subregion="North Africa", yoy_change_pct=""))
    n = len(rows)
    summary = dict(
        base,
        source_page=17,
        summary_source_page=4,
        arrivals_by_air=10 * n,
        arrivals_by_sea=2 * n,
        total_arrivals=12 * n,
        summary_total_arrivals=12 * n,
        previous_year_arrivals=8 * n,
        summary_previous_year_arrivals=8 * n,
        ytd_derived_from_monthly="false",
        yoy_change_pct="50.100",
        summary_yoy_change_pct="50.00",
        previous_year_ytd_arrivals=9999,
    )
    checks = {
        name: {"PASS": 1, "ERROR": 0, "WARNING": 0}
        for name in (
            "duplicate_detail",
            "detail_air_plus_sea",
            "national_detail_monthly",
            "national_monthly_summary",
        )
    }
    checks["national_ytd_from_months"] = {"PASS": 1, "ERROR": 0, "WARNING": 1}
    quality = dict(
        year=year,
        month=month,
        status="WARNING",
        detailed_record_count=n,
        source_file=pdf,
        country_table_pages=[15, 16, 17],
        monthly_summary=summary,
        checks=checks,
        issues=[{"severity": "WARNING", "rule": "national_ytd_from_months", "observed": 9999}],
    )
    write_csv(folder / "country_arrivals.csv", COUNTRY_FIELDS, rows)
    write_csv(folder / "monthly_summary.csv", SUMMARY_FIELDS, [summary])
    write_json(folder / "data_quality_report.json", quality)
    return folder


def booking_fixture(root, year=2025, ids=(1, 2)):
    folder = root / f"year={year}"
    rows = [
        dict(
            booking_id=f"B-{year}-{number:06d}",
            booking_date=f"{year - 1}-12-31",
            check_in_date=f"{year}-01-01",
            check_out_date=f"{year}-01-04",
            destination="colombo",
            hotel_id="H-colombo-01",
            country="Unspecified",
            room_type="deluxe",
            booking_channel="direct",
            guests=2,
            rooms=2,
            nights=3,
            nightly_rate_usd="125.53",
            total_amount_usd="753.18",
            booking_status="cancelled",
            payment_status="not_charged",
            is_synthetic="True",
        )
        for number in ids
    ]
    write_csv(folder / "month=01" / "bookings.csv", BOOKING_FIELDS, rows)
    write_json(
        folder / "dataset_metadata.json",
        dict(
            year=year,
            is_synthetic=True,
            record_count=len(rows),
            seed=42,
            reference_date=f"{year}-10-01",
            monthly=[dict(month=1, bookings=len(rows))],
            hotels=[dict(hotel_id="H-colombo-01", destination="colombo")],
            simulation_config={"weights": [1]},
            simulation_assumptions={"example": "original booking value"},
        ),
    )
    return folder


def test_weather_normalization_preserves_nulls_and_units(workspace_tmp_path):
    path = weather_fixture(workspace_tmp_path)
    snapshot = load_weather.read_weather(path, "fixture_location", 2025)
    first, second = snapshot.batches[0].rows
    assert first["weather_date"] == date(2025, 1, 1)
    assert first["temperature_2m_max"] == Decimal("31.25")
    assert first["precipitation_sum"] is None
    assert first["temperature_2m_max_unit"] == "\u00b0C"
    assert second["temperature_2m_max"] is None and second["precipitation_sum"] == 0


@pytest.mark.parametrize("invalid", ["dates", "length", "measurement", "units"])
def test_invalid_weather_partitions(workspace_tmp_path, invalid):
    path = weather_fixture(workspace_tmp_path)
    data = json.loads(path.read_bytes())
    if invalid == "dates":
        data["daily"]["time"][1] = "2025-01-04"
    elif invalid == "length":
        data["daily"]["precipitation_sum"] = [0]
    elif invalid == "measurement":
        data["daily"]["temperature_2m_max"][0] = "31.25"
    else:
        del data["daily_units"]["temperature_2m_min"]
    write_json(path, data)
    with pytest.raises(InvalidSource):
        load_weather.read_weather(path, "fixture_location", 2025)


def test_tourism_market_keys_and_published_values(workspace_tmp_path):
    source = tourism_fixture(workspace_tmp_path)
    snap = load_tourism.read_tourism(source, 2025, 1, {"2025-01"})
    first, second = snap.batches[0].rows
    assert first["market_key"] == load_tourism.market_key(" EUROPE ", " Northern  Europe", "OTHERS")
    assert second["market_key"] != first["market_key"] and first["is_other"] is True
    assert first["yoy_change_pct"] == Decimal("50.125") and second["yoy_change_pct"] is None
    assert first["source_country_name"] == "Others"
    assert first["ytd_change_pct"] == Decimal("-2.501")
    assert snap.batches[1].rows[0]["previous_year_ytd_arrivals"] == 9999
    assert snap.document.source.content == (source / "data_quality_report.json").read_bytes()
    assert fingerprint(snap.sources) == fingerprint(tuple(reversed(snap.sources)))


@pytest.mark.parametrize("invalid", ["error", "critical", "unreviewed", "missing", "total", "duplicate"])
def test_invalid_tourism_partitions(workspace_tmp_path, invalid):
    folder = tourism_fixture(workspace_tmp_path)
    marker = folder / "data_quality_report.json"
    report = json.loads(marker.read_bytes())
    approvals = {"2025-01"}
    if invalid == "error":
        report["status"] = "ERROR"
    elif invalid == "critical":
        report["checks"]["duplicate_detail"]["ERROR"] = 1
    elif invalid == "unreviewed":
        approvals.clear()
    elif invalid in ("missing", "total", "duplicate"):
        detail = folder / "country_arrivals.csv"
        if invalid == "missing":
            detail.unlink()
        else:
            with detail.open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            if invalid == "total":
                rows[0].update(total_arrivals="13", arrivals_by_air="11")
            else:
                rows[1] = rows[0]
            write_csv(detail, COUNTRY_FIELDS, rows)
    write_json(marker, report)
    with pytest.raises(InvalidSource):
        load_tourism.read_tourism(folder, 2025, 1, approvals)


def test_booking_normalization_preserves_quoted_cancelled_values(workspace_tmp_path):
    folder = booking_fixture(workspace_tmp_path)
    snap = load_bookings.read_bookings(folder, 2025)
    row = snap.batches[0].rows[0]
    assert row["booking_date"] == date(2024, 12, 31) and row["check_in_date"] == date(2025, 1, 1)
    assert row["total_amount_usd"] == Decimal("753.18")
    assert (row["booking_status"], row["payment_status"], row["is_synthetic"]) == (
        "cancelled",
        "not_charged",
        True,
    )
    assert snap.document.source.content == (folder / "dataset_metadata.json").read_bytes()


@pytest.mark.parametrize(
    "field,value",
    [
        ("booking_id", "B-2025-000002"),
        ("is_synthetic", "False"),
        ("check_in_date", "2025-02-01"),
        ("total_amount_usd", "1.00"),
        ("nights", "4"),
        ("payment_status", "paid"),
    ],
)
def test_invalid_booking_snapshots(workspace_tmp_path, field, value):
    folder = booking_fixture(workspace_tmp_path)
    file = folder / "month=01" / "bookings.csv"
    with file.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    rows[0][field] = value
    write_csv(file, BOOKING_FIELDS, rows)
    with pytest.raises(InvalidSource):
        load_bookings.read_bookings(folder, 2025)


@pytest.fixture
def sources(workspace_tmp_path):
    w = weather_fixture(workspace_tmp_path / "weather")
    t = tourism_fixture(workspace_tmp_path / "tourism_v2")
    b = booking_fixture(workspace_tmp_path / "bookings")
    return w, t, b


def snapshot_jobs(sources, year=2025):
    w, t, b = sources
    key = f"year={year}/month=01"
    return {
        "weather": lambda _: [
            Job(
                "weather",
                f"location=fixture_location/{key}",
                lambda: load_weather.read_weather(w, "fixture_location", year),
            )
        ],
        "tourism": lambda _: [
            Job("tourism", key, lambda: load_tourism.read_tourism(t, year, 1, {f"{year}-01"}))
        ],
        "bookings": lambda _: [Job("bookings", f"year={year}", lambda: load_bookings.read_bookings(b, year))],
    }


@pytest.fixture
def offline_database(sources, monkeypatch):
    """Exercise Core statements in SQLite. PostgreSQL-specific DDL is tested separately."""
    engine = create_engine("sqlite://")
    meta = MetaData()
    pks = {
        "weather_daily": {"location_id", "weather_date"},
        "tourism_arrivals": {"year", "month", "market_key"},
        "tourism_monthly_summary": {"year", "month"},
        "bookings": {"booking_id"},
    }
    types = {date: Date, int: Integer, str: Text, bool: Boolean, Decimal: Numeric}
    for builder in snapshot_jobs(sources).values():
        for batch in builder(2025)[0].prepare().batches:
            columns = []
            for name in batch.rows[0]:
                example = next((row[name] for row in batch.rows if row[name] is not None), None)
                columns.append(
                    Column(name, types.get(type(example), Text), primary_key=name in pks[batch.table])
                )
            Table(batch.table, meta, *columns, Column("loaded_at", DateTime, server_default=func.now()))
    Table(
        "pipeline_runs",
        meta,
        Column("run_id", Uuid, primary_key=True),
        Column("dataset_selection", Text),
        Column("reporting_year", Integer),
        Column("started_at", DateTime),
        Column("completed_at", DateTime),
        Column("status", Text),
        Column("row_counts", JSON),
        Column("error_message", Text),
    )
    Table(
        "partition_loads",
        meta,
        Column("load_id", Integer, primary_key=True),
        Column("run_id", Uuid),
        Column("dataset", Text),
        Column("partition_key", Text),
        Column("source_sha256", Text),
        Column("records_loaded", Integer),
        Column("completed_at", DateTime),
        Column("status", Text),
        Column("error_message", Text),
    )
    for name, extra in (
        (
            "data_quality_reports",
            [Column("month", Integer, primary_key=True), Column("validation_status", Text)],
        ),
        ("booking_dataset_metadata", [Column("record_count", Integer)]),
    ):
        Table(
            name,
            meta,
            Column("run_id", Uuid, primary_key=True),
            Column("year", Integer, primary_key=True),
            Column("source_file", Text),
            Column("source_sha256", Text),
            Column("document", Text),
            *extra,
        )
    meta.create_all(engine)
    monkeypatch.setattr(audit, "partition_lock", lambda *_: None)
    monkeypatch.setattr(audit, "upsert_insert", sqlite_insert)
    try:
        yield engine, dict(meta.tables)
    finally:
        engine.dispose()


def test_idempotency_checksum_skip_force_and_repair(offline_database, sources):
    engine, tables = offline_database
    jobs = snapshot_jobs(sources)
    assert audit.run_loading(engine, tables, "all", 2025, jobs) == 0
    assert audit.run_loading(engine, tables, "all", 2025, jobs) == 0
    loads = tables["partition_loads"]
    with engine.begin() as conn:
        assert conn.scalar(select(func.count()).select_from(loads).where(loads.c.status == "SKIPPED")) == 3
        conn.execute(update(tables["tourism_arrivals"]).values(ytd_arrivals=0))
    assert audit.run_loading(engine, tables, "tourism", 2025, jobs) == 0
    with engine.begin() as conn:
        assert conn.scalars(select(tables["tourism_arrivals"].c.ytd_arrivals)).all() == [150, 150]
        conn.execute(delete(tables["data_quality_reports"]))
    assert audit.run_loading(engine, tables, "tourism", 2025, jobs) == 0
    assert audit.run_loading(engine, tables, "weather", 2025, jobs, force=True) == 0
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(tables["weather_daily"])) == 2
        assert conn.scalar(select(func.count()).select_from(loads).where(loads.c.status == "SUCCESS")) == 6
        assert conn.scalar(select(tables["data_quality_reports"].c.document)) == (
            sources[1] / "data_quality_report.json"
        ).read_text(encoding="utf-8")
        assert conn.scalar(select(tables["booking_dataset_metadata"].c.document)) == (
            sources[2] / "dataset_metadata.json"
        ).read_text(encoding="utf-8")


def test_rollback_audits_failure_and_continues_other_partitions(offline_database, sources):
    engine, tables = offline_database
    jobs = snapshot_jobs(sources)
    assert audit.run_loading(engine, tables, "tourism", 2025, jobs) == 0
    smaller = tourism_fixture(sources[1].parents[1], smaller=True)
    assert smaller == sources[1]

    def fail_summary(_conn, _cursor, statement, *_):
        if statement.startswith("INSERT INTO tourism_monthly_summary"):
            raise IntegrityError(statement, {}, Exception("sensitive driver detail"))

    event.listen(engine, "before_cursor_execute", fail_summary)
    try:
        assert audit.run_loading(engine, tables, "all", 2025, jobs) == 1
    finally:
        event.remove(engine, "before_cursor_execute", fail_summary)
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(tables["tourism_arrivals"])) == 2
        assert conn.scalar(select(tables["tourism_monthly_summary"].c.total_arrivals)) == 24
        assert conn.scalar(select(func.count()).select_from(tables["data_quality_reports"])) == 1
        assert conn.scalar(select(func.count()).select_from(tables["bookings"])) == 2
        loads = tables["partition_loads"]
        failed = conn.execute(select(loads).where(loads.c.status == "FAILED")).one()
        assert failed.records_loaded == 0 and len(failed.source_sha256) == 64
        assert "sensitive driver detail" not in failed.error_message
        runs = tables["pipeline_runs"]
        run = conn.execute(select(runs).where(runs.c.run_id == failed.run_id)).one()
        assert run.status == "FAILED" and run.completed_at is not None
        assert (
            run.row_counts["tourism"]["failed_partitions"] == 1
            and run.row_counts["bookings"]["loaded_rows"] == 2
        )
    assert audit.run_loading(engine, tables, "tourism", 2025, jobs) == 0
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(tables["tourism_arrivals"])) == 1
        assert conn.scalar(select(tables["tourism_monthly_summary"].c.total_arrivals)) == 12


def test_smaller_bookings_replace_only_selected_year(offline_database, sources):
    engine, tables = offline_database
    jobs = snapshot_jobs(sources)
    prior = booking_fixture(sources[2].parent, 2024, ids=(99,))
    old_jobs = {
        "bookings": lambda _: [Job("bookings", "year=2024", lambda: load_bookings.read_bookings(prior, 2024))]
    }
    assert audit.run_loading(engine, tables, "bookings", 2024, old_jobs) == 0
    assert audit.run_loading(engine, tables, "bookings", 2025, jobs) == 0
    booking_fixture(sources[2].parent, ids=(2,))
    assert audit.run_loading(engine, tables, "bookings", 2025, jobs) == 0
    with engine.connect() as conn:
        rows = conn.execute(select(tables["bookings"]).order_by(tables["bookings"].c.booking_id)).all()
        assert [row.booking_id for row in rows] == ["B-2024-000099", "B-2025-000002"]
        assert rows[1].total_amount_usd == Decimal("753.18") and rows[1].booking_status == "cancelled"


def test_booking_audit_failure_rolls_back_yearly_replacement(offline_database, sources):
    engine, tables = offline_database
    jobs = snapshot_jobs(sources)
    assert audit.run_loading(engine, tables, "bookings", 2025, jobs) == 0
    booking_fixture(sources[2].parent, ids=(3,))

    def fail_document(_conn, _cursor, statement, *_):
        if statement.startswith("INSERT INTO booking_dataset_metadata"):
            raise IntegrityError(statement, {}, Exception("failed metadata insert"))

    event.listen(engine, "before_cursor_execute", fail_document)
    try:
        assert audit.run_loading(engine, tables, "bookings", 2025, jobs) == 1
    finally:
        event.remove(engine, "before_cursor_execute", fail_document)
    with engine.connect() as conn:
        bookings = tables["bookings"]
        assert conn.scalars(select(bookings.c.booking_id).order_by(bookings.c.booking_id)).all() == [
            "B-2025-000001",
            "B-2025-000002",
        ]
        assert conn.scalar(select(tables["booking_dataset_metadata"].c.record_count)) == 2
        loads = tables["partition_loads"]
        assert conn.scalar(select(func.count()).select_from(loads).where(loads.c.status == "FAILED")) == 1


def isolated_test_url(configured):
    """Accept only the dedicated database and login, with no driver overrides."""
    try:
        url = make_url(configured)
    except (ValueError, ArgumentError):
        raise ValueError("Invalid TOURISM_TEST_DATABASE_URL.") from None
    if (
        url.drivername != "postgresql+psycopg"
        or url.database != POSTGRES_TEST_DATABASE
        or url.username != POSTGRES_TEST_ROLE
        or not url.host
        or not url.password
        or url.query
    ):
        raise ValueError(
            "Use a postgresql+psycopg URL for tourism_dw_test and tourism_dw_test_runner, "
            "with an explicit host and password and without query options."
        )
    return url


def verify_test_connection(dbapi_connection, _record, _proxy):
    """Verify the backend database and role before allowing any test writes."""
    with dbapi_connection.cursor() as cursor:
        cursor.execute("""
            SELECT current_database(), session_user, current_user,
                   r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls
                       OR EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members WHERE member = r.oid)
                       OR EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = 'tourism_dw' AND datdba = r.oid),
                   EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = current_database() AND datdba = r.oid)
            FROM pg_catalog.pg_roles r WHERE r.rolname = session_user
        """)
        identity = cursor.fetchone()
    dbapi_connection.rollback()
    if identity != (POSTGRES_TEST_DATABASE, POSTGRES_TEST_ROLE, POSTGRES_TEST_ROLE, False, True):
        raise RuntimeError("PostgreSQL test writes require tourism_dw_test and its restricted owner role.")


@pytest.mark.parametrize(
    "configured",
    [
        "postgresql+psycopg://tourism_dw_test_runner:test-only@127.0.0.1:5434/tourism_dw",
        "postgresql+psycopg://tourism_app:test-only@127.0.0.1:5434/tourism_dw_test",
        "postgresql+psycopg://tourism_dw_test_runner:test-only@127.0.0.1:5434/tourism_dw_test?dbname=tourism_dw",
    ],
)
def test_integration_url_rejects_unsafe_targets(configured):
    with pytest.raises(ValueError, match="Use a postgresql\\+psycopg URL"):
        isolated_test_url(configured)


def test_integration_url_accepts_dedicated_database():
    url = isolated_test_url(
        "postgresql+psycopg://tourism_dw_test_runner:test-only@127.0.0.1:5434/tourism_dw_test"
    )
    assert (url.database, url.username, url.port) == (POSTGRES_TEST_DATABASE, POSTGRES_TEST_ROLE, 5434)


@pytest.mark.parametrize(
    ("database", "active_role", "elevated", "owns_test_database", "allowed"),
    [
        (POSTGRES_TEST_DATABASE, POSTGRES_TEST_ROLE, False, True, True),
        ("tourism_dw", POSTGRES_TEST_ROLE, False, False, False),
        (POSTGRES_TEST_DATABASE, "tourism_app", False, True, False),
        (POSTGRES_TEST_DATABASE, POSTGRES_TEST_ROLE, True, True, False),
        (POSTGRES_TEST_DATABASE, POSTGRES_TEST_ROLE, False, False, False),
    ],
)
def test_integration_connection_guard(database, active_role, elevated, owns_test_database, allowed):
    dbapi = MagicMock()
    cursor = dbapi.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = (database, POSTGRES_TEST_ROLE, active_role, elevated, owns_test_database)
    if allowed:
        verify_test_connection(dbapi, None, None)
    else:
        with pytest.raises(RuntimeError, match="test writes require"):
            verify_test_connection(dbapi, None, None)
    dbapi.rollback.assert_called_once_with()


@pytest.mark.postgres_integration
def test_postgresql_migrations_and_loading_in_separate_database(workspace_tmp_path):
    configured = os.getenv("TOURISM_TEST_DATABASE_URL")
    if not configured:
        pytest.skip("Set TOURISM_TEST_DATABASE_URL for the dedicated tourism_dw_test database.")
    try:
        url = isolated_test_url(configured)
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)
    engine = create_engine(url, hide_parameters=True)
    event.listen(engine, "checkout", verify_test_connection)
    try:
        initialize(engine)
        assert initialize(engine) == []
        year = 2096
        files = (
            weather_fixture(workspace_tmp_path, year),
            tourism_fixture(workspace_tmp_path, year),
            booking_fixture(workspace_tmp_path, year),
        )
        jobs = snapshot_jobs(files, year)
        tables = audit.load_tables(engine)
        assert audit.run_loading(engine, tables, "all", year, jobs, force=True) == 0
        assert audit.run_loading(engine, tables, "all", year, jobs) == 0
        bookings = tables["bookings"]
        with engine.connect() as conn:
            assert (
                conn.scalar(
                    select(func.count())
                    .select_from(bookings)
                    .where(
                        bookings.c.check_in_date.between(date(year, 1, 1), date(year, 12, 31)),
                    )
                )
                == 2
            )
            runs, loads = tables["pipeline_runs"], tables["partition_loads"]
            latest = conn.scalar(
                select(runs.c.run_id)
                .where(runs.c.reporting_year == year)
                .order_by(runs.c.started_at.desc())
                .limit(1)
            )
            assert (
                conn.scalar(
                    select(func.count())
                    .select_from(loads)
                    .where(
                        loads.c.run_id == latest,
                        loads.c.status == "SKIPPED",
                    )
                )
                == 3
            )
    finally:
        engine.dispose()
