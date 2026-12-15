#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
    actionlint)
        url=https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz
        sha=8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8
        ;;
    gitleaks)
        url=https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz
        sha=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
        ;;
    *) printf '%s\n' 'Usage: install-ci-tool.sh {actionlint|gitleaks} destination' >&2; exit 2 ;;
esac

destination=${2:?Provide the destination directory}
archive=$(mktemp)
trap 'rm -f -- "$archive"' EXIT
curl --fail --silent --show-error --location --proto '=https' --retry 3 -o "$archive" "$url"
printf '%s  %s\n' "$sha" "$archive" | sha256sum --check --status
mkdir -p -- "$destination"
python3.12 - "$archive" "$1" "$destination/$1" <<'PY'
import shutil
import sys
import tarfile
from pathlib import Path

archive, name, destination = sys.argv[1:]
with tarfile.open(archive, "r:gz") as bundle:
    (member,) = (item for item in bundle if item.isfile() and item.name in {name, f"./{name}"})
    with bundle.extractfile(member) as source, Path(destination).open("wb") as output:
        shutil.copyfileobj(source, output)
PY
chmod 0755 "$destination/$1"
