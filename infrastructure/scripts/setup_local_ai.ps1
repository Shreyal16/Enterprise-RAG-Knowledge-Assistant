#Requires -Version 5.1
<#
.SYNOPSIS
    Phase 1 local AI & D: drive setup script for Enterprise AI Knowledge Assistant.

.DESCRIPTION
    - Enforces D: drive storage for OLLAMA_MODELS, Hugging Face/Torch/SentenceTransformers/
      Docling/RapidOCR/pip/npm caches, uploads, exports, and logs.
    - Restarts Ollama after setting OLLAMA_MODELS so the running server uses D:\rag\storage\models\ollama.
    - Checks Docker Desktop WSL2 disk image location (must be on D: BEFORE pulling images).
    - Downloads exact Qwen3-4B-Q3_K_M.gguf (verified via GGUF header), registers qwen3-4b-q3
      in Ollama, pulls nomic-embed-text, and pre-caches cross-encoder/ms-marco-MiniLM-L-6-v2.

.EXAMPLE
    .\infrastructure\scripts\setup_local_ai.ps1 -CheckOnly
    .\infrastructure\scripts\setup_local_ai.ps1 -ConfigureStorage
    .\infrastructure\scripts\setup_local_ai.ps1 -InstallModels
#>
param(
    [switch]$CheckOnly,
    [switch]$ConfigureStorage,
    [switch]$InstallModels,
    [string]$GgufUrl = "https://huggingface.co/unsloth/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q3_K_M.gguf?download=true",
    [string]$StorageRoot = "D:\rag\storage",
    [string]$ExpectedDockerWslDir = "D:\docker\wsl"
)

$ErrorActionPreference = "Stop"

$OllamaModelsDir = Join-Path $StorageRoot "models\ollama"
$LlmGgufDir      = Join-Path $StorageRoot "models\llm"
$LlmGgufPath     = Join-Path $LlmGgufDir "Qwen3-4B-Q3_K_M.gguf"
$RerankerDir     = Join-Path $StorageRoot "models\reranker"
$DoclingDir      = Join-Path $StorageRoot "models\docling"
$RapidOcrDir     = Join-Path $StorageRoot "models\rapidocr"
$HfHome          = Join-Path $StorageRoot "cache\huggingface"
$HfHubCache      = Join-Path $HfHome "hub"
$StHome          = Join-Path $StorageRoot "cache\sentence_transformers"
$TorchHome       = Join-Path $StorageRoot "cache\torch"
$PipCache        = Join-Path $StorageRoot "cache\pip"
$NpmCache        = Join-Path $StorageRoot "cache\npm"
$DocumentsDir    = Join-Path $StorageRoot "documents"
$ExportsDir      = Join-Path $StorageRoot "exports"
$LogsDir         = Join-Path $StorageRoot "logs"
$TmpDir          = Join-Path $StorageRoot "tmp"
$ModelfilePath   = "D:\rag\infrastructure\ollama\Modelfile.qwen3-4b-q3"

$EnvMap = [ordered]@{
    "OLLAMA_MODELS"              = $OllamaModelsDir
    "HF_HOME"                    = $HfHome
    "HUGGINGFACE_HUB_CACHE"      = $HfHubCache
    "SENTENCE_TRANSFORMERS_HOME" = $StHome
    "TORCH_HOME"                 = $TorchHome
    "PIP_CACHE_DIR"              = $PipCache
    "NPM_CONFIG_CACHE"           = $NpmCache
}

function Write-Section([string]$Title) {
    Write-Host ""
    Write-Host "=== $Title ===" -ForegroundColor Cyan
}

function Restart-OllamaService {
    Write-Section "Restarting Ollama so OLLAMA_MODELS takes effect"
    $procs = Get-Process -Name "ollama", "ollama app" -ErrorAction SilentlyContinue
    if ($procs) {
        Write-Host "Stopping running Ollama processes: $($procs.Id -join ', ')"
        $procs | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    }

    # Ensure current shell picks up new OLLAMA_MODELS
    $env:OLLAMA_MODELS = $OllamaModelsDir

    $ollamaExe = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ollamaExe) {
        $candidate = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $candidate) { $ollamaExe = $candidate }
    }

    if ($ollamaExe) {
        Write-Host "Starting Ollama server detached with OLLAMA_MODELS=$OllamaModelsDir"
        Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden
        Start-Sleep -Seconds 3
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5
            Write-Host "Ollama is responding at http://127.0.0.1:11434 (models loaded: $($resp.models.Count))" -ForegroundColor Green
        } catch {
            Write-Warning "Ollama started but /api/tags did not respond yet. Check logs or wait a few seconds."
        }
    } else {
        Write-Warning "Ollama executable not found. Install Ollama first, then re-run this script with -ConfigureStorage."
    }
}

function Check-DockerWslLocation {
    Write-Section "Docker Desktop WSL2 Disk Image Check"
    $settingsCandidates = @(
        (Join-Path $env:APPDATA "Docker\settings-store.json"),
        (Join-Path $env:APPDATA "Docker\settings.json")
    )
    $found = $false
    foreach ($sf in $settingsCandidates) {
        if (Test-Path $sf) {
            $found = $true
            try {
                $json = Get-Content $sf -Raw | ConvertFrom-Json
                $loc = $json.DataFolder
                if ($loc) {
                    if ($loc.ToUpper().StartsWith("D:")) {
                        Write-Host "[OK] Docker DataFolder is on D: -> $loc ($sf)" -ForegroundColor Green
                    } else {
                        Write-Warning "[ACTION REQUIRED] Docker DataFolder is NOT on D:! Found: $loc"
                        Write-Host "Move it in Docker Desktop -> Settings -> Resources -> Advanced -> Disk image location -> $ExpectedDockerWslDir"
                    }
                } else {
                    Write-Host "[INFO] DataFolder not explicitly set in $sf (Docker Desktop default is usually C:\Users\<user>\AppData\Local\Docker\wsl)." -ForegroundColor Yellow
                    Write-Host "Before pulling images, set Disk image location in Docker Desktop to: $ExpectedDockerWslDir"
                }
            } catch {
                Write-Warning "Could not parse $sf : $_"
            }
        }
    }
    if (-not $found) {
        Write-Host "[INFO] Docker Desktop settings file not found (not installed or not launched yet)." -ForegroundColor Yellow
        Write-Host "After installing Docker Desktop and BEFORE pulling images:"
        Write-Host "  Settings -> Resources -> Advanced -> Disk image location -> $ExpectedDockerWslDir"
        Write-Host "  Click 'Apply & Restart'."
    }
}

if (-not ($CheckOnly -or $ConfigureStorage -or $InstallModels)) {
    $CheckOnly = $true
}

if ($CheckOnly) {
    Write-Section "Running Storage & Environment Diagnostic"
    python D:\rag\infrastructure\scripts\storage_diagnostic.py
    Check-DockerWslLocation
    Write-Section "Tool Availability"
    foreach ($tool in @("python", "node", "npm", "git", "docker", "ollama", "nvidia-smi")) {
        $cmd = Get-Command $tool -ErrorAction SilentlyContinue
        if ($cmd) { Write-Host "[OK] $tool -> $($cmd.Source)" -ForegroundColor Green }
        else { Write-Host "[MISSING] $tool" -ForegroundColor Yellow }
    }
    exit 0
}

if ($ConfigureStorage) {
    Write-Section "Creating D: drive storage, model, cache, upload, export & log directories"
    $allDirs = @(
        $OllamaModelsDir, $LlmGgufDir, $RerankerDir, $DoclingDir, $RapidOcrDir,
        $HfHome, $HfHubCache, $StHome, $TorchHome, $PipCache, $NpmCache,
        $DocumentsDir, $ExportsDir, $LogsDir, $TmpDir, $ExpectedDockerWslDir
    )
    foreach ($d in $allDirs) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
        Write-Host "Ensured: $d"
    }

    Write-Section "Setting persistent User environment variables on D: drive"
    foreach ($kv in $EnvMap.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($kv.Key, $kv.Value, "User")
        Set-Item -Path "Env:$($kv.Key)" -Value $kv.Value
        Write-Host "Set $($kv.Key) = $($kv.Value)"
    }

    Write-Section "Configuring npm & pip cache locations on D:"
    if (Get-Command npm -ErrorAction SilentlyContinue) {
        npm config set cache $NpmCache | Out-Null
        Write-Host "npm cache -> $NpmCache"
    }

    Restart-OllamaService
    Check-DockerWslLocation
    Write-Section "Post-configuration Storage Diagnostic"
    python D:\rag\infrastructure\scripts\storage_diagnostic.py
}

if ($InstallModels) {
    Write-Section "Pre-flight D: drive & Ollama verification"
    if (-not $env:OLLAMA_MODELS -or -not $env:OLLAMA_MODELS.ToUpper().StartsWith("D:")) {
        throw "OLLAMA_MODELS must be set to D:\rag\storage\models\ollama first. Run with -ConfigureStorage."
    }
    if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        throw "Ollama is not installed or not on PATH. Install Ollama for Windows, then re-run."
    }
    New-Item -ItemType Directory -Force -Path $LlmGgufDir, $RerankerDir, $HfHubCache, $StHome | Out-Null

    Write-Section "1/3 Downloading exact Qwen3-4B-Q3_K_M.gguf to $LlmGgufPath"
    if (-not (Test-Path $LlmGgufPath)) {
        curl.exe -L --fail --retry 3 -o $LlmGgufPath $GgufUrl
    } else {
        Write-Host "File already exists: $LlmGgufPath"
    }

    Write-Section "Verifying GGUF header quantization is MOSTLY_Q3_K_M"
    python D:\rag\infrastructure\scripts\verify_gguf_quant.py $LlmGgufPath
    if ($LASTEXITCODE -ne 0) {
        throw "GGUF quantization verification failed! Aborting Ollama registration."
    }

    Write-Section "Registering qwen3-4b-q3 in Ollama (stored in $env:OLLAMA_MODELS)"
    ollama create qwen3-4b-q3 -f $ModelfilePath
    if ($LASTEXITCODE -ne 0) { throw "ollama create qwen3-4b-q3 failed." }

    Write-Section "2/3 Pulling nomic-embed-text in Ollama"
    ollama pull nomic-embed-text
    if ($LASTEXITCODE -ne 0) { throw "ollama pull nomic-embed-text failed." }

    Write-Section "3/3 Pre-caching CrossEncoder (cross-encoder/ms-marco-MiniLM-L-6-v2) on D:"
    $pyCacheCmd = @"
import os
os.environ['HF_HOME'] = r'$HfHome'
os.environ['HUGGINGFACE_HUB_CACHE'] = r'$HfHubCache'
os.environ['SENTENCE_TRANSFORMERS_HOME'] = r'$StHome'
from sentence_transformers import CrossEncoder
model = CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2', cache_folder=r'$RerankerDir')
print('CrossEncoder cached successfully in', r'$RerankerDir')
"@
    python -c $pyCacheCmd
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "sentence-transformers is not installed yet in Python; CrossEncoder cache step skipped until venv/deps are installed in Phase 2."
    }

    Write-Section "Installed Ollama Models"
    ollama list
}
