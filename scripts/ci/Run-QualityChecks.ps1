$root = Join-Path $PSScriptRoot '../..'
$python = Join-Path $root '.venv-quality/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Error 'Create .venv-quality and install requirements-dev.txt first.'
    exit 1
}

& $python (Join-Path $PSScriptRoot 'run_quality_checks.py') @args
exit $LASTEXITCODE
