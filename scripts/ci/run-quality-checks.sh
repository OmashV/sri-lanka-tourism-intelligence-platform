#!/bin/sh
set -eu

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
python="$script_dir/../../.venv-quality/bin/python"
if [ ! -x "$python" ]; then
    printf '%s\n' 'Create .venv-quality and install requirements-dev.txt first.' >&2
    exit 1
fi

exec "$python" "$script_dir/run_quality_checks.py" "$@"
