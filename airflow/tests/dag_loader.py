"""Load real Airflow DAG modules with side-effect checks around DAG parsing."""

import importlib
import importlib.util
from pathlib import Path
from unittest.mock import patch


def load_dag_module(name):
    # croniter checks the Python executable's architecture on its first import.
    importlib.import_module("croniter")
    path = Path(__file__).resolve().parents[1] / "dags" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    with (
        patch("subprocess.run", side_effect=AssertionError("DAG parsing started a subprocess")),
        patch("socket.socket.connect", side_effect=AssertionError("DAG parsing opened a connection")),
    ):
        spec.loader.exec_module(module)
    return module
