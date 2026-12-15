"""Validate Compose combinations and tracked Power BI project metadata."""

import argparse
import json
import os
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


def validate_powerbi():
    files = subprocess.check_output(["git", "ls-files", "-z", "--", "dashboards/powerbi"], cwd=ROOT)
    tracked = {Path(name) for name in files.decode("utf-8").split("\0") if name}
    documents = {
        path: json.loads((ROOT / path).read_text(encoding="utf-8-sig"))
        for path in tracked
        if path.suffix.lower() in {".json", ".pbip", ".pbir", ".pbism"}
    }
    projects = {path: document for path, document in documents.items() if path.suffix.lower() == ".pbip"}
    if not projects:
        raise SystemExit("No tracked Power BI project descriptor found.")
    untracked = 0
    for path, project in sorted(projects.items()):
        artifacts = project.get("artifacts") if isinstance(project, dict) else None
        if not (isinstance(artifacts, list) and artifacts and isinstance(project.get("version"), str)):
            raise SystemExit(f"Invalid Power BI project descriptor: {path}")
        for artifact in artifacts:
            report = artifact.get("report") if isinstance(artifact, dict) else None
            reference = report.get("path") if isinstance(report, dict) else None
            relative = PureWindowsPath(reference) if isinstance(reference, str) else PureWindowsPath()
            if (
                relative.drive
                or relative.root
                or ".." in relative.parts
                or relative.suffix.lower() != ".report"
            ):
                raise SystemExit(f"Invalid relative Power BI report path in {path}")
            report_path = path.parent.joinpath(*relative.parts)
            tracked_report = any(report_path in item.parents for item in tracked)
            if tracked_report and report_path / "definition.pbir" not in documents:
                raise SystemExit(f"Tracked Power BI report is missing definition.pbir: {report_path}")
            if not tracked_report:
                print(f"Referenced report definition is outside the tracked checkout: {report_path}")
                untracked += 1
    message = f"Power BI — {len(documents)} tracked JSON metadata files checked, {untracked} report references outside checkout."
    print(message)
    write_summary(f"- {message}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("compose", "powerbi"))
    if parser.parse_args().check == "compose":
        validate_compose()
    else:
        validate_powerbi()
