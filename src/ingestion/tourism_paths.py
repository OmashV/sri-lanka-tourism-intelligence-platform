"""Shared output path configuration for tourism pipelines."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TOURISM_OUTPUT_DIR = Path("data") / "processed" / "tourism_v2"
LEGACY_TOURISM_DIR = PROJECT_ROOT / "data" / "processed" / "tourism"


def resolve_tourism_output_dir(override: str | Path | None = None) -> Path:
    """Use a project-relative default and resolve overrides from the working directory."""
    if override is None:
        return PROJECT_ROOT / DEFAULT_TOURISM_OUTPUT_DIR
    return Path(override).absolute()
