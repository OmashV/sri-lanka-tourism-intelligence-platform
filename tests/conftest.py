"""Shared fixtures for ingestion tests."""

from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


@pytest.fixture
def workspace_tmp_path(pytestconfig: pytest.Config) -> Iterator[Path]:
    """Give each file-based test its own writable directory inside the project."""
    with TemporaryDirectory(prefix=".pytest-tmp-", dir=pytestconfig.rootpath) as directory:
        yield Path(directory)
