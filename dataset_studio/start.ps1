param([int]$Port = 8766, [string]$DatasetRoot = 'E:\lerobot_datasets')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$url = "http://127.0.0.1:$Port"
try {
    $studioStatus = Invoke-RestMethod -Uri "$url/api/bootstrap" -TimeoutSec 2
    if ($studioStatus.app_name -eq 'lerobot-dataset-studio') {
        Write-Host "Dataset Studio is already running: $url"
        exit 0
    }
} catch { }
Write-Host "Open $url in your browser. Keep this window open while using Dataset Studio."
$pythonPath = 'C:\Users\Lenovo\miniconda3\envs\lerobot0-6-1\python.exe'
if (Test-Path -LiteralPath $pythonPath) {
    & $pythonPath -u server.py --root $DatasetRoot --port $Port
} elseif (Get-Command uv -ErrorAction SilentlyContinue) {
    uv run python server.py --root $DatasetRoot --port $Port
} else {
    python -u server.py --root $DatasetRoot --port $Port
}
