param(
    [switch]$NoInference
)
$ErrorActionPreference = "Stop"
$env:HF_HOME = "D:\rag\storage\cache\huggingface"
$env:HUGGINGFACE_HUB_CACHE = "D:\rag\storage\cache\huggingface\hub"
$env:RERANKER_CACHE_DIR = "D:\rag\storage\models\reranker"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
$argsList = @("D:\rag\infrastructure\scripts\verify_offline.py")
if ($NoInference) { $argsList += "--no-inference" }
& "D:\rag\.venv\Scripts\python.exe" @argsList
exit $LASTEXITCODE
