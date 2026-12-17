"""Validate Compose combinations and tracked Power BI project metadata."""

import argparse
import json
import os
import posixpath
import subprocess
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from run_quality_checks import ROOT, write_summary

COMPOSE_STACKS = (
    ("compose.yaml",),
    ("compose.yaml", "compose.airflow.yaml"),
    ("compose.yaml", "compose.storage.yaml"),
    ("compose.yaml", "compose.airflow.yaml", "compose.storage.yaml", "compose.storage-airflow.yaml"),
    ("storage/integration/compose.yaml",),
    ("storage/integration/compose.yaml", "storage/integration/compose.e2e.yaml"),
)


def validate_compose():
    env = {
        **os.environ,
        "POSTGRES_DB": "tourism_ci_config",
        "POSTGRES_USER": "tourism_ci_config",
        "POSTGRES_PASSWORD": "ci-config-only",
        "AIRFLOW_LOCAL_FERNET_KEY": "ci-config-only",
        "AIRFLOW_LOCAL_JWT_SECRET": "ci-config-only",
        "AIRFLOW_LOCAL_API_SECRET": "ci-config-only",
        "AIRFLOW_METADATA_PASSWORD": "ci-config-only",
        "LOCAL_S3_ACCESS_KEY": "ci-config-only",
        "LOCAL_S3_SECRET_KEY": "ci-config-only",
    }
    with TemporaryDirectory(prefix="tourism-ci-config-") as directory:
        env_file = Path(directory) / "fixture.env"
        env_file.touch()
        for files in COMPOSE_STACKS:
            print(f"Validating {' + '.join(files)}", flush=True)
            command = ["docker", "compose", "--env-file", str(env_file), "-p", "tourism-ci-config"]
            for file in files:
                command.extend(("-f", file))
            subprocess.run([*command, "config", "--quiet"], cwd=ROOT, env=env, check=True)
    write_summary(f"- Compose — {len(COMPOSE_STACKS)} combinations validated without starting services.")


def resolve_powerbi_reference(parent, reference, project_root, suffix, *, allow_parent=False):
    relative = PureWindowsPath(reference) if isinstance(reference, str) else PureWindowsPath()
    if (
        relative.drive
        or relative.root
        or relative.suffix.lower() != suffix
        or (not allow_parent and ".." in relative.parts)
    ):
        raise SystemExit(f"Invalid Power BI {suffix} reference under {parent}: {reference!r}")
    target = Path(posixpath.normpath(parent.joinpath(*relative.parts).as_posix()))
    if not target.is_relative_to(project_root):
        raise SystemExit(f"Power BI {suffix} reference leaves the project folder: {target}")
    return target


def validate_powerbi():
    files = subprocess.check_output(["git", "ls-files", "-z", "--", "dashboards/powerbi"], cwd=ROOT)
    tracked = {Path(name) for name in files.decode("utf-8").split("\0") if name}
    documents = {
        path: json.loads((ROOT / path).read_text(encoding="utf-8-sig"))
        for path in tracked
        if path.suffix.lower() in {".json", ".pbip", ".pbir", ".pbism", ".bim"} or path.name == ".platform"
    }
    projects = {path: document for path, document in documents.items() if path.suffix.lower() == ".pbip"}
    if not projects:
        raise SystemExit("No tracked Power BI project descriptor found.")
    local_models = 0
    for path, project in sorted(projects.items()):
        artifacts = project.get("artifacts") if isinstance(project, dict) else None
        if not (isinstance(artifacts, list) and artifacts and isinstance(project.get("version"), str)):
            raise SystemExit(f"Invalid Power BI project descriptor: {path}")
        for artifact in artifacts:
            report = artifact.get("report") if isinstance(artifact, dict) else None
            reference = report.get("path") if isinstance(report, dict) else None
            report_path = resolve_powerbi_reference(path.parent, reference, path.parent, ".report")
            definition = documents.get(report_path / "definition.pbir")
            if not isinstance(definition, dict):
                raise SystemExit(
                    f"Missing tracked Power BI report descriptor: {report_path / 'definition.pbir'}"
                )
            if not ({report_path / "report.json", report_path / "definition/report.json"} & documents.keys()):
                raise SystemExit(f"Missing tracked Power BI report definition: {report_path}")

            dataset = definition.get("datasetReference")
            by_path = dataset.get("byPath") if isinstance(dataset, dict) else None
            model_reference = by_path.get("path") if isinstance(by_path, dict) else None
            model_path = resolve_powerbi_reference(
                report_path, model_reference, path.parent, ".semanticmodel", allow_parent=True
            )
            if not isinstance(documents.get(model_path / "definition.pbism"), dict):
                raise SystemExit(
                    f"Missing tracked Power BI model descriptor: {model_path / 'definition.pbism'}"
                )
            if not ({model_path / "model.bim", model_path / "definition/model.tmdl"} & tracked):
                raise SystemExit(f"Missing tracked Power BI model definition: {model_path}")
            local_models += 1
    message = (
        f"Power BI — {len(documents)} tracked JSON metadata files checked, "
        f"{local_models} report-to-model references resolved."
    )
    print(message)
    write_summary(f"- {message}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("compose", "powerbi"))
    if parser.parse_args().check == "compose":
        validate_compose()
    else:
        validate_powerbi()
