#Requires -Version 5.1
<#
.SYNOPSIS
    Runs active protocol health checks against PostgreSQL 16, Qdrant, Memurai, Ollama,
    and optionally FastAPI (/api/health/summary). Exits non-zero if any required check fails.
#>
param(
    [switch]$IncludeApi
)

$ErrorActionPreference = "Continue"
$failures = 0

function Check-Item([string]$Name, [bool]$Ok, [string]$Detail) {
    if ($Ok) {
        Write-Host "[OK]   $Name — $Detail" -ForegroundColor Green
    } else {
        Write-Host "[FAIL] $Name — $Detail" -ForegroundColor Red
        $script:failures++
    }
}

# 1. PostgreSQL
$pgIsReady = "D:\rag\runtime\postgres\bin\pg_isready.exe"
if (Test-Path $pgIsReady) {
    $out = & $pgIsReady -h 127.0.0.1 -p 5432 2>&1 | Out-String
    Check-Item "PostgreSQL 16" ($LASTEXITCODE -eq 0) $out.Trim()
} else {
    Check-Item "PostgreSQL 16" $false "pg_isready.exe not found at $pgIsReady"
}

# 2. Qdrant
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:6333/healthz" -TimeoutSec 3 -UseBasicParsing
    Check-Item "Qdrant" ($resp.StatusCode -eq 200) "HTTP $($resp.StatusCode): $($resp.Content.Trim())"
} catch {
    Check-Item "Qdrant" $false $_.Exception.Message
}

# 3. Memurai (Redis-compatible)
$memCli = "D:\rag\runtime\memurai\Memurai\memurai-cli.exe"
if (Test-Path $memCli) {
    $pong = (& $memCli -h 127.0.0.1 -p 6379 ping 2>&1 | Out-String).Trim()
    Check-Item "Memurai (Redis)" ($pong -eq "PONG") "PING -> $pong"
} else {
    Check-Item "Memurai (Redis)" $false "memurai-cli.exe not found at $memCli"
}

# 4. Ollama
try {
    $tags = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 3
    $names = ($tags.models | ForEach-Object { $_.name }) -join ", "
    Check-Item "Ollama" $true "models: $names"
} catch {
    Check-Item "Ollama" $false $_.Exception.Message
}

# 5. Optional FastAPI summary
if ($IncludeApi) {
    try {
        $sum = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/health/summary" -TimeoutSec 8
        Check-Item "FastAPI /api/health/summary" ($sum.status -eq "ok") "status=$($sum.status), storage_on_d=$($sum.storage_all_on_required_drive)"
    } catch {
        Check-Item "FastAPI /api/health/summary" $false $_.Exception.Message
    }
}

if ($failures -gt 0) {
    Write-Host ""
    Write-Host "$failures health check(s) failed." -ForegroundColor Red
    exit 1
}
Write-Host ""
Write-Host "All checked services are healthy." -ForegroundColor Green
exit 0
