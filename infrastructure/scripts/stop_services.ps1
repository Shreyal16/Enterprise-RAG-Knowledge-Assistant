#Requires -Version 5.1
<#
.SYNOPSIS
    Gracefully stops Windows-native PostgreSQL 16, Qdrant, Memurai, and optionally Ollama.
#>
param(
    [switch]$IncludeOllama
)

$ErrorActionPreference = "Continue"

$LogsDir    = "D:\rag\storage\logs"
$PgBin      = "D:\rag\runtime\postgres\bin"
$PgData     = "D:\rag\data\postgres"
$MemuraiCli = "D:\rag\runtime\memurai\Memurai\memurai-cli.exe"

# 1. PostgreSQL graceful fast shutdown
if (Test-Path (Join-Path $PgData "postmaster.pid")) {
    Write-Host "Stopping PostgreSQL 16 gracefully ..." -ForegroundColor Cyan
    & (Join-Path $PgBin "pg_ctl.exe") -D $PgData -m fast stop
} else {
    Write-Host "PostgreSQL not running (no postmaster.pid)."
}

# 2. Memurai graceful SHUTDOWN SAVE
if (Test-Path $MemuraiCli) {
    $pong = & $MemuraiCli -h 127.0.0.1 -p 6379 ping 2>$null
    if ($pong -eq "PONG") {
        Write-Host "Stopping Memurai gracefully (SHUTDOWN SAVE) ..." -ForegroundColor Cyan
        & $MemuraiCli -h 127.0.0.1 -p 6379 SHUTDOWN SAVE 2>$null | Out-Null
    }
}
Get-Process -Name "memurai" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $LogsDir "memurai.pid") -Force -ErrorAction SilentlyContinue

# 3. Qdrant graceful stop
$qProcs = Get-Process -Name "qdrant" -ErrorAction SilentlyContinue
if ($qProcs) {
    Write-Host "Stopping Qdrant ..." -ForegroundColor Cyan
    $qProcs | ForEach-Object { $_.CloseMainWindow() | Out-Null }
    Start-Sleep -Seconds 2
    $qProcs = Get-Process -Name "qdrant" -ErrorAction SilentlyContinue
    if ($qProcs) { $qProcs | Stop-Process -Force -ErrorAction SilentlyContinue }
}
Remove-Item (Join-Path $LogsDir "qdrant.pid") -Force -ErrorAction SilentlyContinue

# 4. Ollama (only when requested)
if ($IncludeOllama) {
    $oProcs = Get-Process -Name "ollama", "ollama app" -ErrorAction SilentlyContinue
    if ($oProcs) {
        Write-Host "Stopping Ollama ..." -ForegroundColor Cyan
        $oProcs | Stop-Process -Force -ErrorAction SilentlyContinue
    }
    Remove-Item (Join-Path $LogsDir "ollama.pid") -Force -ErrorAction SilentlyContinue
}

Write-Host "Shutdown sequence complete." -ForegroundColor Green
