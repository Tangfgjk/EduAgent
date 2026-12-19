# Serve a precompiled local bundle. Use -Build after changing frontend sources.
param([switch]$Build, [ValidateRange(1024,65535)][int]$Port = 3782)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$web = Join-Path $projectRoot 'web'
$runtime = Join-Path $projectRoot 'data/user/runtime'
$bundle = Join-Path $web '.next-wenjin-local/standalone'
$server = Join-Path $bundle 'server.js'
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    throw "Port $Port already in use. Stop the previous frontend first."
}
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$env:DEEPTUTOR_API_BASE_URL = 'http://127.0.0.1:8001'
$env:DEEPTUTOR_NEXT_DIST_DIR = '.next-wenjin-local'
$env:NEXT_TELEMETRY_DISABLED = '1'
if ($Build -or !(Test-Path $server)) {
    Push-Location $web
    try {
        npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
    } finally { Pop-Location }
}
$env:PORT = "$Port"
$env:HOSTNAME = '127.0.0.1'
Start-Process -FilePath (Get-Command node.exe).Source -ArgumentList 'server.js' -WorkingDirectory $bundle -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtime "web-$Port.log") -RedirectStandardError (Join-Path $runtime "web-$Port-error.log") -PassThru | Select-Object Id
