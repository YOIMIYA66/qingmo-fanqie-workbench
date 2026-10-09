[CmdletBinding()]
param([int]$Port = 8000)
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $repoRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw '请先运行 scripts/setup-fanqie.ps1' }
& $python (Join-Path $PSScriptRoot 'run_fanqie.py') --port $Port
if ($LASTEXITCODE -ne 0) { throw '工作台服务已退出，请查看上方错误' }
