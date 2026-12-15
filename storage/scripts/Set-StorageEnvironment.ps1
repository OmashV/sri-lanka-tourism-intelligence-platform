# Create the local SeaweedFS credentials once and load only storage settings.
& {
    $ErrorActionPreference = 'Stop'
    $project = if ($PSScriptRoot) {
        (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
    } else {
        (Get-Location).ProviderPath
    }
    $settingsPath = Join-Path $project '.env.storage'
    $templatePath = Join-Path $project '.env.storage.example'
    $credentialNames = @('LOCAL_S3_ACCESS_KEY', 'LOCAL_S3_SECRET_KEY')
    $names = @('S3_BACKEND', 'S3_ENDPOINT_URL', 'S3_REGION') + $credentialNames + @(
        'S3_BRONZE_BUCKET', 'S3_SILVER_BUCKET', 'S3_GOLD_BUCKET'
    )

    if (-not (Test-Path -LiteralPath $settingsPath -PathType Leaf)) {
        $template = [IO.File]::ReadAllText($templatePath)
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        try {
            foreach ($name in $credentialNames) {
                $size = if ($name -eq 'LOCAL_S3_ACCESS_KEY') { 10 } else { 32 }
                $bytes = [byte[]]::new($size)
                $random.GetBytes($bytes)
                $key = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
                $template = [regex]::Replace($template, "(?m)^${name}=\r?$", "$name=$key")
            }
        } finally {
            $random.Dispose()
        }

        $temporaryPath = Join-Path $project ('.env.storage.' + [Guid]::NewGuid().ToString('N') + '.tmp')
        try {
            [IO.File]::WriteAllText($temporaryPath, $template, [Text.UTF8Encoding]::new($false))
            try {
                [IO.File]::Move($temporaryPath, $settingsPath)
            } catch [IO.IOException] {
                # Another invocation may have installed its credentials first.
                if (-not (Test-Path -LiteralPath $settingsPath -PathType Leaf)) { throw }
            }
        } finally {
            if (Test-Path -LiteralPath $temporaryPath) { Remove-Item -LiteralPath $temporaryPath }
        }
    }

    $settings = @{}
    foreach ($line in [IO.File]::ReadAllLines($settingsPath)) {
        if ($line -cmatch '^([A-Z][A-Z0-9_]*)=([^\s]+)$' -and $Matches[1] -cin $names) {
            $name = $Matches[1]
            if ($settings.ContainsKey($name)) { throw "Duplicate setting $name in .env.storage." }
            $settings[$name] = $Matches[2]
        } elseif ($line -notmatch '^\s*(?:#.*)?$') {
            throw 'Use one unquoted NAME=value setting per line in .env.storage.'
        }
    }
    foreach ($name in $names) {
        if (-not $settings.ContainsKey($name)) { throw "Missing $name in .env.storage." }
    }
    if ($settings['S3_BACKEND'] -cne 'local' -or
        $settings['LOCAL_S3_ACCESS_KEY'] -cnotmatch '^[a-f0-9]{20}$' -or
        $settings['LOCAL_S3_SECRET_KEY'] -cnotmatch '^[a-f0-9]{64}$') {
        throw 'Expected local mode and generated local key formats in .env.storage.'
    }
    foreach ($name in $names) {
        [Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
    }
    Write-Output 'Local storage settings loaded into this PowerShell session.'
}
