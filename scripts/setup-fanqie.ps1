[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $repoRoot
try {
    Get-Command uv -ErrorAction Stop | Out-Null
    Get-Command npm -ErrorAction Stop | Out-Null
    if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
        uv venv .venv --python 3.12
        if ($LASTEXITCODE -ne 0) { throw '创建 Python 环境失败' }
    }
    $python = Join-Path $repoRoot '.venv/Scripts/python.exe'
    uv pip install --python $python -r backend/requirements-fanqie.txt
    if ($LASTEXITCODE -ne 0) { throw '安装后端依赖失败' }
    & $python -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw '安装 Chromium 失败' }
    & $python scripts/configure_fanqie.py
    if ($LASTEXITCODE -ne 0) { throw '本机配置未完成' }
    Push-Location frontend
    try {
        npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw '安装前端依赖失败' }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
    } finally { Pop-Location }
    & $python scripts/run_fanqie.py --migrate-only
    if ($LASTEXITCODE -ne 0) { throw '数据库迁移失败' }
    Write-Host '配置完成。运行 scripts/start-fanqie.ps1 启动工作台。'
} finally { Pop-Location }
