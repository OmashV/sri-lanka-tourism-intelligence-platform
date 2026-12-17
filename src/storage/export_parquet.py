"""Export the selected warehouse year from one read-only PostgreSQL snapshot."""

from calendar import isleap
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import text
from sqlalchemy.engine import Connection

from src.database.connection import get_engine
from src.loading.snapshot_checks import VERIFICATION_SQL

from .sync_files import local_object

BATCH_ROWS = 8192
REFERENCE_2025 = {
    "weather_facts": 1825,
    "tourism_facts": 1032,
    "booking_facts": 10000,
    "tourist_arrivals": 2362521,
    "realized_revenue_usd": "10472291.47",
}
SQL_METRICS = {
    "weather rows": "weather_facts",
    "tourism rows": "tourism_facts",
    "bookings": "booking_facts",
    "current-year arrivals": "tourist_arrivals",
    "realized revenue USD": "realized_revenue_usd",
}


@dataclass(frozen=True)
class Relation:
    layer: str
    name: str
    grain: tuple[str, ...]
    period: str | None = None
    synthetic: bool = False

    @property
    def dataset(self) -> str:
        return f"{self.layer}.{self.name}"

    def path(self, year: int) -> str:
        return f"year={year:04d}/data.parquet" if self.period else "full/data.parquet"


RELATIONS = (
    Relation("silver", "stg_bookings", ("booking_id",), "check_in_date", True),
    Relation("silver", "stg_tourism_arrivals", ("year", "month", "market_key"), "year"),
    Relation("silver", "stg_tourism_monthly_summary", ("year", "month"), "year"),
    Relation("silver", "stg_weather_daily", ("location_id", "weather_date"), "weather_date"),
    Relation("gold", "dim_date", ("date_key",)),
    Relation("gold", "dim_country", ("country_key",)),
    Relation("gold", "dim_location", ("location_key",)),
    Relation("gold", "dim_hotel", ("hotel_key",), synthetic=True),
    Relation("gold", "dim_market", ("market_key",)),
    Relation("gold", "fact_bookings", ("booking_id",), "check_in_date", True),
    Relation("gold", "fact_tourism_arrivals", ("tourism_arrival_key",), "year"),
    Relation("gold", "fact_weather_daily", ("weather_key",), "weather_date"),
    Relation("gold", "mart_tourism_monthly", ("year", "month"), "year"),
    Relation("gold", "mart_tourism_country_annual", ("year", "country_key"), "year"),
    Relation("gold", "mart_booking_monthly_location", ("month_start", "location_key"), "month_start", True),
    Relation("gold", "mart_weather_monthly_location", ("month_start", "location_key"), "month_start"),
)
PG_TYPES = {
    "int2": pa.int16(),
    "int4": pa.int32(),
    "int8": pa.int64(),
    "float4": pa.float32(),
    "float8": pa.float64(),
    "bool": pa.bool_(),
    "date": pa.date32(),
    "timestamp": pa.timestamp("us"),
    "timestamptz": pa.timestamp("us", tz="UTC"),
    "text": pa.string(),
    "varchar": pa.string(),
    "bpchar": pa.string(),
    "uuid": pa.string(),
    "json": pa.string(),
    "jsonb": pa.string(),
}
TEXT_CAST = {"uuid", "json", "jsonb"}


class WarehouseBuildPending(RuntimeError):
    """The staged warehouse inputs have not reached the Gold facts yet."""


@contextmanager
def warehouse_snapshot():
    with get_engine().begin() as connection:
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
        yield connection


def guard_warehouse_export(connection: Connection) -> None:
    """Keep dbt relation swaps out of the read transaction and reject stale facts."""
    connection.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
    relations = ", ".join(sorted(relation.dataset for relation in RELATIONS))
    connection.exec_driver_sql(f"LOCK TABLE {relations} IN ACCESS SHARE MODE")
    for view, fact, grain in (
        ("stg_weather_daily", "fact_weather_daily", "location_id, weather_date"),
        ("stg_tourism_arrivals", "fact_tourism_arrivals", "year, month, market_key"),
        ("stg_bookings", "fact_bookings", "booking_id"),
    ):
        stale = connection.scalar(
            text(f"""
            SELECT EXISTS (
                SELECT 1
                FROM silver.{view} AS staged FULL JOIN gold.{fact} AS built USING ({grain})
                WHERE staged.loaded_at IS DISTINCT FROM built.loaded_at
            )
        """)
        )
        if stale:
            raise WarehouseBuildPending(
                f"Gold relation {fact} is behind staging. Wait for the warehouse build."
            )


def year_parameters(year: int) -> dict:
    return {
        "year": year,
        "first_day": date(year, 1, 1),
        "last_day": date(year, 12, 31),
        "next_year": date(year + 1, 1, 1),
    }


def reconcile_warehouse(connection: Connection, year: int, locations: tuple[str, ...]) -> dict:
    checks = (
        connection.execute(
            text(VERIFICATION_SQL.read_text(encoding="utf-8")),
            {
                **year_parameters(year),
                "location_ids": list(locations),
                "location_count": len(locations),
                "weather_count": len(locations) * (365 + isleap(year)),
                "check_reference": year == 2025,
            },
        )
        .mappings()
        .all()
    )
    failures = [check["metric"] for check in checks if not check["passed"]]
    values = {
        SQL_METRICS[check["metric"]]: check["gold"] for check in checks if check["metric"] in SQL_METRICS
    }
    if failures or values.keys() != REFERENCE_2025.keys():
        raise ValueError("Warehouse reconciliation failed. " + (", ".join(failures) or "Missing metrics."))
    return {
        name: format(values[name], "f") if name == "realized_revenue_usd" else int(values[name])
        for name in values
    }


def check_source_lineage(connection: Connection, year: int, audit: dict) -> None:
    """Match the exact local staging inputs against the latest successful warehouse load."""
    rows = connection.execute(
        text("""
        SELECT DISTINCT ON (p.dataset, p.partition_key)
            p.dataset, p.partition_key, p.source_sha256, p.records_loaded
        FROM audit.partition_loads AS p
        JOIN audit.pipeline_runs AS r USING (run_id)
        WHERE r.reporting_year = :year AND p.status = 'SUCCESS'
        ORDER BY p.dataset, p.partition_key, p.load_id DESC
    """),
        {"year": year},
    )
    known = {(dataset, partition): (digest, count) for dataset, partition, digest, count in rows}
    mismatches = [
        f"{dataset}/{partition}"
        for (dataset, partition), source in audit.items()
        if known.get((dataset, partition)) != source
    ]
    if mismatches:
        raise ValueError(
            f"Local inputs differ from the loaded warehouse snapshot ({len(mismatches)} partitions; "
            f"first: {mismatches[0]})."
        )


def arrow_description(schema: pa.Schema) -> dict:
    return {
        "columns": [
            {"name": field.name, "type": str(field.type), "nullable": field.nullable} for field in schema
        ]
    }


def decimal_type(whole_digits: int, scale: int) -> pa.DataType:
    precision = max(1, whole_digits + scale)
    if precision <= 38:
        return pa.decimal128(precision, scale)
    if precision <= 76:
        return pa.decimal256(precision, scale)
    raise ValueError("A warehouse numeric exceeds Arrow's exact decimal precision.")


def relation_schema(connection: Connection, relation: Relation, scope: str, params: dict):
    columns = connection.execute(
        text("""
        SELECT column_name, udt_name, is_nullable
        FROM information_schema.columns
        WHERE table_schema = :layer AND table_name = :name
        ORDER BY ordinal_position
    """),
        {"layer": relation.layer, "name": relation.name},
    ).all()
    if not columns:
        raise ValueError(f"Missing relation or column permissions for {relation.dataset}.")
    quote = connection.dialect.identifier_preparer.quote
    numerics = [quote(name) for name, kind, _ in columns if kind == "numeric"]
    sizes = []
    if numerics:
        # PostgreSQL unconstrained numeric columns have no declared precision.
        # Size each field from the entire exported scope before streaming rows.
        expressions = ", ".join(
            f"max(length(CAST(trunc(abs({column})) AS text))), max(scale({column}))" for column in numerics
        )
        sizes = list(connection.execute(text(f"SELECT {expressions} {scope}"), params).one())
    numeric_sizes = iter(zip(sizes[::2], sizes[1::2], strict=True))
    fields, projection = [], []
    for name, kind, nullable in columns:
        column = quote(name)
        projection.append(f"CAST({column} AS text) AS {column}" if kind in TEXT_CAST else column)
        if kind == "numeric":
            whole, scale = next(numeric_sizes)
            dtype = decimal_type(whole or 1, scale or 0)
        else:
            dtype = PG_TYPES.get(kind)
            if dtype is None:
                raise ValueError(f"Unsupported PostgreSQL type {kind} for {relation.dataset}.{name}.")
        fields.append(pa.field(name, dtype, nullable=nullable == "YES"))
    return pa.schema(fields), ", ".join(projection)


def write_parquet(path: Path, schema: pa.Schema, rows) -> int:
    """Write bounded row groups while preserving driver-provided Decimal and date values."""
    count = 0
    with pq.ParquetWriter(path, schema, compression="snappy", version="2.6") as writer:
        for batch in rows:
            table = pa.Table.from_pylist([dict(row) for row in batch], schema=schema)
            writer.write_table(table)
            count += table.num_rows
    return count


def export_relations(connection: Connection, year: int, directory: Path, buckets: tuple[str, str, str]):
    objects, schemas = [], {}
    quote = connection.dialect.identifier_preparer.quote
    params = year_parameters(year)
    for relation in RELATIONS:
        scope = f"FROM {quote(relation.layer)}.{quote(relation.name)}"
        if relation.period == "year":
            scope += " WHERE year = :year"
        elif relation.period:
            column = quote(relation.period)
            scope += f" WHERE {column} >= :first_day AND {column} < :next_year"
        schema, projection = relation_schema(connection, relation, scope, params)
        order = ", ".join(map(quote, relation.grain))
        query = text(f"SELECT {projection} {scope} ORDER BY {order}")
        path = relation.path(year)
        file = directory / relation.dataset / path
        file.parent.mkdir(parents=True, exist_ok=True)
        with connection.execute(query, params, execution_options={"yield_per": BATCH_ROWS}) as result:
            count = write_parquet(file, schema, result.mappings().partitions(BATCH_ROWS))
        if not count:
            raise ValueError(f"The warehouse export {relation.dataset} has no rows.")
        schemas[relation.dataset] = arrow_description(schema)
        bucket = buckets[1] if relation.layer == "silver" else buckets[2]
        objects.append(
            local_object(
                file,
                relation.dataset,
                bucket,
                path,
                "parquet",
                f"postgresql:{relation.dataset}",
                rows=count,
                synthetic=relation.synthetic,
            )
        )
    return objects, schemas


def numeric_metrics_match(actual: dict, expected: dict) -> bool:
    if actual.keys() != expected.keys() or actual.keys() != REFERENCE_2025.keys():
        return False
    return all(Decimal(str(value)) == Decimal(str(expected[name])) for name, value in actual.items())
