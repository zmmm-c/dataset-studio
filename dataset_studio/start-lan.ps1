param([int]$Port = 8766, [string]$DatasetRoot = 'E:\lerobot_datasets')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$existing = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($existing) {
    Write-Host "端口 $Port 已被 PID $($existing.OwningProcess) 占用。请先停止旧版工作台，再重新运行本脚本。" -ForegroundColor Yellow
    exit 1
}

$addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*'
} | Select-Object -ExpandProperty IPAddress -Unique)
if ($addresses.Count -eq 0) {
    Write-Host '没有找到可用的局域网 IPv4 地址。' -ForegroundColor Red
    exit 1
}
Write-Host "本机访问: http://127.0.0.1:$Port"
Write-Host '同一局域网内的设备访问:'
$addresses | ForEach-Object { Write-Host ('  http://' + $_ + ':' + $Port) }
Write-Host '首次访问若超时，请在 Windows 防火墙中允许 Python 接收专用网络连接。'
Write-Host '请保持此窗口打开；关闭窗口会停止服务。'

$pythonPath = 'C:\Users\Lenovo\miniconda3\envs\lerobot0-6-1\python.exe'
if (Test-Path -LiteralPath $pythonPath) {
    & $pythonPath -u server.py --root $DatasetRoot --port $Port --host 0.0.0.0
} elseif (Get-Command uv -ErrorAction SilentlyContinue) {
    uv run python server.py --root $DatasetRoot --port $Port --host 0.0.0.0
} else {
    python -u server.py --root $DatasetRoot --port $Port --host 0.0.0.0
}
