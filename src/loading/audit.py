"""Persist staging snapshots and audit their outcomes in PostgreSQL."""

import hashlib
import json
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    MetaData,
    Table,
    Text,
    and_,
    bindparam,
    cast,
    delete,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as upsert_insert
from sqlalchemy.engine import Connection, Engine

from .common import AuditDocument, InvalidSource, Job, RowBatch, Snapshot, fingerprint

LOGGER = logging.getLogger(__name__)
TABLES = {
    "staging": ("weather_daily", "tourism_arrivals", "tourism_monthly_summary", "bookings"),
    "audit": ("pipeline_runs", "partition_loads", "data_quality_reports", "booking_dataset_metadata"),
}
BATCH_SIZE = 1_000


def load_tables(engine: Engine) -> dict[str, Table]:
    """Reflect the migrated tables so column types stay aligned with the SQL schema."""
    metadata = MetaData()
    with engine.connect() as conn:
        return {
            name: Table(name, metadata, schema=schema, autoload_with=conn, resolve_fks=False)
            for schema, names in TABLES.items()
            for name in names
        }


def now() -> datetime:
    return datetime.now(timezone.utc)


def failure_text(exc: Exception) -> str:
    """Keep validation messages, while excluding connection and SQL exception details."""
    if isinstance(exc, InvalidSource):
        return str(exc)
    return f"Partition could not be processed ({type(exc).__name__})."


def partition_lock(conn: Connection, job: Job) -> None:
    """Serialize cooperating writers using a PostgreSQL transaction advisory lock."""
    digest = hashlib.sha256(f"staging/{job.dataset}/{job.key}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def predicate(table: Table, batch: RowBatch):
    conditions = [table.c[key] == value for key, value in batch.keys.items()]
    if batch.dates:
        field, first, last = batch.dates
        conditions.append(table.c[field].between(first, last))
    if not conditions:
        raise ValueError("Staging writes require an explicit partition scope.")
    return and_(*conditions)


def rows_match(conn: Connection, table: Table, batch: RowBatch) -> bool:
    """Check exact row coverage and source values, excluding the load timestamp."""
    fields = tuple(batch.rows[0]) if batch.rows else tuple(table.primary_key.columns.keys())
    actual = conn.execute(select(*(table.c[field] for field in fields)).where(predicate(table, batch)))
    expected = Counter(tuple(row[field] for field in fields) for row in batch.rows)
    return Counter(tuple(row) for row in actual) == expected


def apply_rows(conn: Connection, table: Table, batch: RowBatch) -> None:
    """Replace or upsert a scoped batch and validate the resulting table contents."""
    if batch.upsert:
        base = upsert_insert(table)
        fields = {
            name: base.excluded[name] for name in batch.rows[0] if name not in table.primary_key.columns
        }
        fields["loaded_at"] = func.now()
        statement = base.on_conflict_do_update(index_elements=list(table.primary_key.columns), set_=fields)
    else:
        conn.execute(delete(table).where(predicate(table, batch)))
        statement = insert(table)
    for start in range(0, len(batch.rows), BATCH_SIZE):
        conn.execute(statement, batch.rows[start : start + BATCH_SIZE])
    if not rows_match(conn, table, batch):
        raise InvalidSource(f"Staged rows in {batch.table} did not match the validated snapshot.")


def document_fields(document: AuditDocument) -> dict[str, Any]:
    return dict(document.fields, source_file=document.source.name, source_sha256=document.source.sha256)


def save_document(conn: Connection, table: Table, run_id: UUID, document: AuditDocument) -> None:
    """Use PostgreSQL json to retain the supplied JSON text, including numeric representation."""
    statement = insert(table).values(
        run_id=run_id,
        **document_fields(document),
        document=cast(bindparam("payload", type_=Text), table.c.document.type),
    )
    conn.execute(statement, {"payload": document.source.text})


def document_matches(conn: Connection, table: Table, run_id: UUID, document: AuditDocument) -> bool:
    fields = document_fields(document)
    statement = select(cast(table.c.document, Text)).where(
        table.c.run_id == run_id,
        *(table.c[name] == value for name, value in fields.items()),
    )
    return conn.scalar(statement) == document.source.text


def last_success(conn: Connection, table: Table, job: Job):
    """Find the last committed success, irrespective of later skips or failures."""
    return conn.execute(
        select(table.c.run_id, table.c.source_sha256, table.c.records_loaded)
        .where(
            table.c.dataset == job.dataset,
            table.c.partition_key == job.key,
            table.c.status == "SUCCESS",
        )
        .order_by(table.c.load_id.desc())
        .limit(1)
    ).first()


def can_skip(conn: Connection, tables: dict[str, Table], job: Job, snapshot: Snapshot, digest: str) -> bool:
    previous = last_success(conn, tables["partition_loads"], job)
    if previous is None or previous.source_sha256 != digest or previous.records_loaded != snapshot.records:
        return False
    document = snapshot.document
    if document and not document_matches(conn, tables[document.table], previous.run_id, document):
        return False
    return all(rows_match(conn, tables[batch.table], batch) for batch in snapshot.batches)


@dataclass(frozen=True)
class Outcome:
    status: str
    count: int = 0
    message: str | None = None


def record_partition(
    conn: Connection, table: Table, run_id: UUID, job: Job, digest: str | None, outcome: Outcome
) -> None:
    conn.execute(
        insert(table),
        dict(
            run_id=run_id,
            dataset=job.dataset,
            partition_key=job.key,
            source_sha256=digest,
            records_loaded=outcome.count,
            completed_at=now(),
            status=outcome.status,
            error_message=outcome.message,
        ),
    )


def load_partition(
    engine: Engine, tables: dict[str, Table], run_id: UUID, job: Job, *, force: bool
) -> Outcome:
    """Commit staging and audit together. Commit a failure separately after rollback."""
    digest = None
    try:
        with engine.begin() as conn:
            partition_lock(conn, job)
            snapshot = job.prepare()
            digest = fingerprint(snapshot.sources)
            if not force and can_skip(conn, tables, job, snapshot, digest):
                outcome = Outcome("SKIPPED")
            else:
                for batch in snapshot.batches:
                    apply_rows(conn, tables[batch.table], batch)
                if snapshot.document:
                    document_table = tables[snapshot.document.table]
                    save_document(conn, document_table, run_id, snapshot.document)
                    if not document_matches(conn, document_table, run_id, snapshot.document):
                        raise InvalidSource("The stored audit document does not match the source JSON.")
                outcome = Outcome("SUCCESS", snapshot.records)
            record_partition(conn, tables["partition_loads"], run_id, job, digest, outcome)
        return outcome
    except Exception as exc:
        outcome = Outcome("FAILED", message=failure_text(exc))
        with engine.begin() as conn:
            record_partition(conn, tables["partition_loads"], run_id, job, digest, outcome)
        return outcome


def log_event(level: int, event: str, **fields: object) -> None:
    LOGGER.log(level, "%s", json.dumps(dict(event=event, **fields)))


def run_loading(
    engine: Engine,
    tables: dict[str, Table],
    selection: str,
    year: int,
    discover: dict[str, Callable[[int], list[Job]]],
    *,
    force: bool = False,
) -> int:
    """Create the pipeline run and load independent partitions across selected datasets."""
    run_id = uuid4()
    runs = tables["pipeline_runs"]
    with engine.begin() as conn:
        conn.execute(
            insert(runs),
            dict(
                run_id=run_id,
                dataset_selection=selection,
                reporting_year=year,
                started_at=now(),
                status="RUNNING",
                row_counts={},
            ),
        )
    counts = {}
    for dataset in tuple(discover) if selection == "all" else (selection,):
        counts[dataset] = dict(
            loaded_rows=0, successful_partitions=0, skipped_partitions=0, failed_partitions=0
        )
        try:
            jobs = discover[dataset](year)
        except Exception as exc:
            # Run discovery failures through the same audit path as partition validation failures.
            def failed_discovery(error: Exception = exc) -> Snapshot:
                raise error

            jobs = [Job(dataset, f"year={year:04d}", failed_discovery)]
        for job in jobs:
            outcome = load_partition(engine, tables, run_id, job, force=force)
            counter = {
                "SUCCESS": "successful_partitions",
                "SKIPPED": "skipped_partitions",
                "FAILED": "failed_partitions",
            }
            counts[dataset][counter[outcome.status]] += 1
            counts[dataset]["loaded_rows"] += outcome.count
            log_event(
                logging.ERROR if outcome.message else logging.INFO,
                "partition_load",
                run_id=str(run_id),
                dataset=dataset,
                partition=job.key,
                status=outcome.status,
                records=outcome.count,
                error=outcome.message,
            )
    failed = sum(count["failed_partitions"] for count in counts.values())
    status = "FAILED" if failed else "SUCCESS"
    with engine.begin() as conn:
        conn.execute(
            update(runs).where(runs.c.run_id == run_id),
            dict(
                status=status,
                completed_at=now(),
                row_counts=counts,
                error_message=f"{failed} partition(s) failed. See audit.partition_loads." if failed else None,
            ),
        )
    log_event(
        logging.ERROR if failed else logging.INFO,
        "pipeline_run",
        run_id=str(run_id),
        status=status,
        counts=counts,
    )
    return int(bool(failed))
