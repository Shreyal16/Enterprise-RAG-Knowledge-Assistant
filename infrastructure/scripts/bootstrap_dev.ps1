#Requires -Version 5.1
<#
.SYNOPSIS
    Bootstraps Python venv (D:\rag\.venv), backend core deps, and React frontend deps
    with ALL caches forced onto D:\rag\storage\cache\.
#>
param(
    [switch]$InstallAI
)

$ErrorActionPreference = "Stop"

$env:PIP_CACHE_DIR = "D:\rag\storage\cache\pip"
$env:NPM_CONFIG_CACHE = "D:\rag\storage\cache\npm"
$env:HF_HOME = "D:\rag\storage\cache\huggingface"
$env:HUGGINGFACE_HUB_CACHE = "D:\rag\storage\cache\huggingface\hub"
$env:SENTENCE_TRANSFORMERS_HOME = "D:\rag\storage\cache\sentence_transformers"
$env:TORCH_HOME = "D:\rag\storage\cache\torch"

New-Item -ItemType Directory -Force -Path $env:PIP_CACHE_DIR, $env:NPM_CONFIG_CACHE | Out-Null

if (-not (Test-Path "D:\rag\.venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment at D:\rag\.venv ..." -ForegroundColor Cyan
    python -m venv D:\rag\.venv
}

Write-Host "Installing core backend requirements (cache: $env:PIP_CACHE_DIR) ..." -ForegroundColor Cyan
& D:\rag\.venv\Scripts\python.exe -m pip install --upgrade pip
& D:\rag\.venv\Scripts\pip.exe install -r D:\rag\server\requirements.txt

if ($InstallAI) {
    Write-Host "Installing heavy local AI/Docling/OCR/Ragas requirements (cache: $env:PIP_CACHE_DIR) ..." -ForegroundColor Cyan
    & D:\rag\.venv\Scripts\pip.exe install -r D:\rag\server\requirements-ai.txt
}

Write-Host "Installing frontend packages in D:\rag\client (cache: $env:NPM_CONFIG_CACHE) ..." -ForegroundColor Cyan
Push-Location D:\rag\client
try {
    npm install --cache $env:NPM_CONFIG_CACHE
} finally {
    Pop-Location
}

Write-Host "Done! Run unit tests with:" -ForegroundColor Green
Write-Host "  D:\rag\.venv\Scripts\pytest.exe D:\rag\server\app\tests\unit"
