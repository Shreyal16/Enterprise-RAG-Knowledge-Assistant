#Requires -Version 5.1
<#
.SYNOPSIS
    Starts all Windows-native local development services on D: drive:
    PostgreSQL 16, Qdrant, Memurai Developer Edition, and Ollama (if stopped).
    No WSL2, no Docker Desktop, no admin rights required.
#>
param(
    [switch]$SkipOllama
)

$ErrorActionPreference = "Stop"

$LogsDir      = "D:\rag\storage\logs"
$PgBin        = "D:\rag\runtime\postgres\bin"
$PgData       = "D:\rag\data\postgres"
$QdrantExe    = "D:\rag\runtime\qdrant\qdrant.exe"
$QdrantCfg    = "D:\rag\infrastructure\qdrant\config.yaml"
$QdrantData   = "D:\rag\data\qdrant"
$MemuraiExe   = "D:\rag\runtime\memurai\Memurai\memurai.exe"
$MemuraiCfg   = "D:\rag\infrastructure\memurai\memurai.conf"
$RedisData    = "D:\rag\data\redis"
$OllamaExe    = "D:\Ollama\ollama.exe"
$OllamaModels = "D:\rag\storage\models\ollama"

New-Item -ItemType Directory -Force -Path $LogsDir, $PgData, $QdrantData, $RedisData | Out-Null

function Test-PortOpen([int]$Port) {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $ar = $c.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $ar.AsyncWaitHandle.WaitOne(500)
        if ($ok -and $c.Connected) { $c.Close(); return $true }
        $c.Close()
        return $false
    } catch { return $false }
}

# 1. PostgreSQL 16
if (Test-PortOpen 5432) {
    Write-Host "[OK] PostgreSQL already listening on 127.0.0.1:5432" -ForegroundColor Green
} elseif (Test-Path (Join-Path $PgData "PG_VERSION")) {
    Write-Host "Starting PostgreSQL 16 (data: $PgData) ..." -ForegroundColor Cyan
    & (Join-Path $PgBin "pg_ctl.exe") -D $PgData -l (Join-Path $LogsDir "postgres.log") start
} else {
    Write-Warning "PostgreSQL cluster not initialized at $PgData yet (missing PG_VERSION)."
}

# 2. Qdrant
if (Test-PortOpen 6333) {
    Write-Host "[OK] Qdrant already listening on 127.0.0.1:6333" -ForegroundColor Green
} elseif (Test-Path $QdrantExe) {
    Write-Host "Starting Qdrant (storage: $QdrantData) ..." -ForegroundColor Cyan
    $env:QDRANT__TELEMETRY_DISABLED = "true"
    $env:QDRANT__STORAGE__STORAGE_PATH = $QdrantData
    $proc = Start-Process -FilePath $QdrantExe -ArgumentList "--config-path", $QdrantCfg `
        -RedirectStandardOutput (Join-Path $LogsDir "qdrant.log") `
        -RedirectStandardError (Join-Path $LogsDir "qdrant.err.log") `
        -WindowStyle Hidden -PassThru
    $proc.Id | Set-Content (Join-Path $LogsDir "qdrant.pid")
} else {
    Write-Warning "Qdrant binary missing at $QdrantExe"
}

# 3. Memurai Developer Edition (Redis-compatible broker)
if (Test-PortOpen 6379) {
    Write-Host "[OK] Memurai/Redis already listening on 127.0.0.1:6379" -ForegroundColor Green
} elseif (Test-Path $MemuraiExe) {
    Write-Host "Starting Memurai Developer (persistence: $RedisData) ..." -ForegroundColor Cyan
    $proc = Start-Process -FilePath $MemuraiExe -ArgumentList $MemuraiCfg `
        -WorkingDirectory $RedisData -WindowStyle Hidden -PassThru
    $proc.Id | Set-Content (Join-Path $LogsDir "memurai.pid")
} else {
    Write-Warning "Memurai binary missing at $MemuraiExe"
}

# 4. Ollama (existing native Windows CUDA install)
if (-not $SkipOllama) {
    if (Test-PortOpen 11434) {
        Write-Host "[OK] Ollama already listening on 127.0.0.1:11434" -ForegroundColor Green
    } elseif (Test-Path $OllamaExe) {
        Write-Host "Starting Ollama (OLLAMA_MODELS=$OllamaModels) ..." -ForegroundColor Cyan
        $env:OLLAMA_MODELS = $OllamaModels
        $env:OLLAMA_HOST = "127.0.0.1:11434"
        $proc = Start-Process -FilePath $OllamaExe -ArgumentList "serve" `
            -RedirectStandardOutput (Join-Path $LogsDir "ollama.log") `
            -RedirectStandardError (Join-Path $LogsDir "ollama.err.log") `
            -WindowStyle Hidden -PassThru
        $proc.Id | Set-Content (Join-Path $LogsDir "ollama.pid")
    } else {
        Write-Warning "Ollama binary missing at $OllamaExe"
    }
}

Start-Sleep -Seconds 2
& D:\rag\infrastructure\scripts\health_check.ps1
