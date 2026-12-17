#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."

for suite in "$@"; do
    case "$suite" in
        quality) directory=.venv-quality; packages=(-r requirements-dev.txt) ;;
        core) directory=.venv; packages=(-r requirements.txt -c requirements-dev.txt pytest-cov) ;;
        storage) directory=.venv-storage; packages=(-r requirements-storage.txt -c requirements-dev.txt pytest pytest-cov) ;;
        dbt) directory=.venv-dbt; packages=(-r requirements-dbt.txt dbt-core==1.11.17) ;;
        *) printf 'Unknown CI environment: %s\n' "$suite" >&2; exit 2 ;;
    esac
    python3.12 -m venv "$directory"
    "$directory/bin/python" -m pip --disable-pip-version-check install --upgrade -r requirements-bootstrap.txt
    "$directory/bin/python" -m pip --disable-pip-version-check install "${packages[@]}"
    "$directory/bin/python" -m pip --disable-pip-version-check check
done
