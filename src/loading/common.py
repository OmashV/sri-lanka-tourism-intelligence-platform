"""Shared source validation, lineage and snapshot types for staging loaders."""

import csv
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from src.ingestion.generate_bookings import read_rows
from src.ingestion.tourism_paths import PROJECT_ROOT


class InvalidSource(ValueError):
    """A source file or snapshot did not satisfy the loading contract."""


@dataclass(frozen=True)
class SourceFile:
    path: Path
    content: bytes

    @classmethod
    def read(cls, path: Path) -> "SourceFile":
        try:
            return cls(path, path.read_bytes())
        except OSError as exc:
            raise InvalidSource(f"Cannot read {path.name} ({type(exc).__name__}).") from exc

    @property
    def name(self) -> str:
        return (
            self.path.relative_to(PROJECT_ROOT) if self.path.is_relative_to(PROJECT_ROOT) else self.path
        ).as_posix()

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    @property
    def text(self) -> str:
        return self.content.decode("utf-8-sig")

    def json_object(self) -> dict[str, Any]:
        try:
            document = json.loads(self.text, parse_float=Decimal, parse_constant=invalid_constant)
        except ValueError as exc:
            raise InvalidSource(f"Invalid JSON in {self.path.name}.") from exc
        if not isinstance(document, dict):
            raise InvalidSource(f"{self.path.name} must contain a JSON object.")
        return document

    def verify_marker(self) -> None:
        """Check the completion marker again after reading its dependent files."""
        if self.content != self.read(self.path).content:
            raise InvalidSource(f"{self.path.name} changed while reading the snapshot.")


def csv_rows(source: SourceFile, fields: tuple[str, ...]) -> list[dict[str, str]]:
    try:
        return read_rows(source.content, set(fields))
    except (ValueError, csv.Error) as exc:
        raise InvalidSource(f"Malformed CSV or incomplete header in {source.path.name}.") from exc


def invalid_constant(_value: str) -> None:
    raise ValueError("Non-finite JSON numbers are invalid.")


def fingerprint(sources: tuple[SourceFile, ...]) -> str:
    """Hash the file contents and their names, with stable boundaries and order."""
    entries = sorted((source.name, source.sha256) for source in sources)
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


def integer(value: object, field_name: str, minimum: int = 0) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            value = int(value)
        except ValueError:
            raise InvalidSource(f"{field_name} is outside the supported integer range.") from None
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise InvalidSource(f"{field_name} must be an integer of at least {minimum}.")
    return value


def numeric(value: object, field_name: str) -> Decimal:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise InvalidSource(f"{field_name} must contain a number.")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise InvalidSource(f"{field_name} must contain a number.") from None
    if not result.is_finite():
        raise InvalidSource(f"{field_name} must contain a finite number.")
    return result


def iso_date(value: object, field_name: str) -> date:
    try:
        if isinstance(value, str):
            result = date.fromisoformat(value)
            if result.isoformat() == value:
                return result
    except ValueError:
        pass
    raise InvalidSource(f"{field_name} must use YYYY-MM-DD.")


def boolean(value: str, field_name: str) -> bool:
    normalized = value.casefold()
    if normalized not in ("true", "false"):
        raise InvalidSource(f"{field_name} must be true or false.")
    return normalized == "true"


def required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise InvalidSource(f"{field_name} must contain text.")
    return value


@dataclass(frozen=True)
class RowBatch:
    """Rows for one staging table, restricted to an explicit replacement scope."""

    table: str
    rows: list[dict[str, Any]]
    keys: dict[str, Any] = field(default_factory=dict)
    dates: tuple[str, date, date] | None = None
    upsert: bool = False


@dataclass(frozen=True)
class AuditDocument:
    table: str
    source: SourceFile
    fields: dict[str, Any]


@dataclass(frozen=True)
class Snapshot:
    sources: tuple[SourceFile, ...]
    batches: tuple[RowBatch, ...]
    document: AuditDocument | None = None

    @property
    def records(self) -> int:
        return sum(len(batch.rows) for batch in self.batches)


@dataclass(frozen=True)
class Job:
    dataset: str
    key: str
    prepare: Callable[[], Snapshot]
