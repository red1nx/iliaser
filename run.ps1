# iliaser - launcher script for Windows (PowerShell). Keeps everything inside the project directory.
#   .\run.ps1 setup | login <ilias-url> [--terminal] | check | courses | sync [...] | test
$ErrorActionPreference = "Stop"
$P = $PSScriptRoot
Set-Location $P

$env:UV_UNMANAGED_INSTALL = "$P\.tools\bin"
$env:UV_NO_MODIFY_PATH = "1"
$env:UV_CACHE_DIR = "$P\.cache\uv"
$env:UV_PYTHON_INSTALL_DIR = "$P\.tools\python"
$env:UV_PYTHON_PREFERENCE = "only-managed"
$env:UV_PYTHON_INSTALL_BIN = "0"
$env:UV_PYTHON_INSTALL_REGISTRY = "0"
$env:UV_TOOL_DIR = "$P\.tools\uv-tools"
$env:UV_TOOL_BIN_DIR = "$P\.tools\uv-tools\bin"
$env:UV_PROJECT_ENVIRONMENT = "$P\.venv"
$env:UV_NO_CONFIG = "1"
$env:PLAYWRIGHT_BROWSERS_PATH = "$P\.tools\ms-playwright"
$env:PLAYWRIGHT_SKIP_BROWSER_GC = "1"
$env:TEMP = "$P\.cache\tmp"
$env:TMP = "$P\.cache\tmp"
$env:TMPDIR = "$P\.cache\tmp"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = $P
$env:PYTHONUTF8 = "1"

New-Item -ItemType Directory -Force "$P\.cache\tmp", "$P\.cache\uv", "$P\.tools\bin" | Out-Null
$uv = "$P\.tools\bin\uv.exe"

function Invoke-Uv {
    & $uv @args
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$cmd = if ($args.Count) { $args[0] } else { "help" }
$rest = @($args | Select-Object -Skip 1)

if ($cmd -eq "help") {
    Get-Content $PSCommandPath -TotalCount 2
    exit 0
}
if ($cmd -eq "setup") {
    if (-not (Test-Path $uv)) {
        $installer = "$P\.cache\tmp\uv-install.ps1"
        Invoke-WebRequest -UseBasicParsing https://astral.sh/uv/install.ps1 -OutFile $installer
        & powershell -NoProfile -ExecutionPolicy Bypass -File $installer
        Remove-Item $installer
    }
    Invoke-Uv python install
    Invoke-Uv sync
    Invoke-Uv run playwright install chromium
    Write-Host ">> Setup complete."
    exit 0
}
if (-not (Test-Path $uv)) {
    Write-Host "uv is missing. Please run .\run.ps1 setup first."
    exit 1
}
if ($cmd -eq "test") {
    Invoke-Uv run python -m unittest discover -s tests -v @rest
} else {
    Invoke-Uv run python -m iliaser @args
}
