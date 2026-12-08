# Generate and load local-only Airflow secrets using Windows DPAPI.
& {
    $ErrorActionPreference = 'Stop'
    $projectDirectory = if ($PSScriptRoot) {
        Join-Path $PSScriptRoot '..\..'
    } else {
        (Get-Location).ProviderPath
    }
    if (-not (Test-Path -LiteralPath (Join-Path $projectDirectory 'compose.airflow.yaml') -PathType Leaf)) {
        throw 'Run the Airflow setup from the repository root.'
    }

    $secretsDirectory = Join-Path $projectDirectory '.airflow-local'
    $secretsFile = Join-Path $secretsDirectory 'secrets.json'
    $formats = [ordered]@{
        AIRFLOW_METADATA_PASSWORD = '^[a-f0-9]{64}$'
        AIRFLOW_LOCAL_JWT_SECRET = '^[a-f0-9]{64}$'
        AIRFLOW_LOCAL_API_SECRET = '^[a-f0-9]{64}$'
        AIRFLOW_LOCAL_FERNET_KEY = '^[A-Za-z0-9_-]{43}=$'
    }

    if (-not (Test-Path -LiteralPath $secretsFile -PathType Leaf)) {
        $null = New-Item -ItemType Directory -Path $secretsDirectory -Force
        $protected = [ordered]@{}
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        try {
            foreach ($name in $formats.Keys) {
                $bytes = [byte[]]::new(32)
                $random.GetBytes($bytes)
                if ($name -eq 'AIRFLOW_LOCAL_FERNET_KEY') {
                    $value = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
                } else {
                    $value = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
                }
                $protected[$name] = ConvertFrom-SecureString (ConvertTo-SecureString $value -AsPlainText -Force)
            }
        } finally {
            $random.Dispose()
        }

        $temporaryFile = Join-Path $secretsDirectory ([Guid]::NewGuid().ToString('N') + '.tmp')
        try {
            $protected | ConvertTo-Json | Set-Content -LiteralPath $temporaryFile -Encoding Ascii
            try {
                [IO.File]::Move($temporaryFile, $secretsFile)
            } catch [IO.IOException] {
                if (-not (Test-Path -LiteralPath $secretsFile -PathType Leaf)) { throw }
            }
        } finally {
            if (Test-Path -LiteralPath $temporaryFile) {
                Remove-Item -LiteralPath $temporaryFile
            }
        }
    }

    $protected = Get-Content -LiteralPath $secretsFile -Raw | ConvertFrom-Json
    $values = @{}
    foreach ($name in $formats.Keys) {
        $secret = ConvertTo-SecureString $protected.$name
        $value = [PSCredential]::new('airflow', $secret).GetNetworkCredential().Password
        if ($value -cnotmatch $formats[$name]) {
            throw "Invalid local Airflow secret format for $name. Use the original Windows account and secrets file."
        }
        $values[$name] = $value
    }
    foreach ($name in $formats.Keys) {
        [Environment]::SetEnvironmentVariable($name, $values[$name], 'Process')
    }
    Write-Output 'Airflow secrets loaded into this PowerShell session.'
}
