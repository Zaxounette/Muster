param(
    [switch]$Frontend,
    [switch]$E2E,
    [switch]$All,
    [string]$VenvPath
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

if (-not $VenvPath) {
    $VenvPath = Join-Path $RepoRoot ".venv"
}

$Python = Join-Path $VenvPath "Scripts\python.exe"
$Mypy = Join-Path $VenvPath "Scripts\mypy.exe"
$Ruff = Join-Path $VenvPath "Scripts\ruff.exe"

if (-not (Test-Path $Python)) {
    throw "Python not found at $Python. Pass -VenvPath to specify your virtualenv."
}

function Invoke-Step {
    param(
        [string]$Name,
        [scriptblock]$Action
    )
    Write-Host "==> $Name" -ForegroundColor Cyan
    & $Action
    if ($LASTEXITCODE -ne 0) {
        throw "Step '$Name' failed with exit code $LASTEXITCODE."
    }
}

Push-Location $RepoRoot
try {
    Invoke-Step "mypy" { & $Mypy }
    Invoke-Step "ruff check src tests" { & $Ruff check src tests }
    Invoke-Step "check_lock.py" { & $Python scripts/check_lock.py }
    Invoke-Step "pip check" { & $Python -m pip check }
    Invoke-Step "pytest" { & $Python -m pytest -p no:warnings -q }
    Invoke-Step "spec_test" { & $Python -m muster.spec_test specs/acme.yaml specs/acme.tests.yaml }

    if ($Frontend -or $All) {
        Push-Location (Join-Path $RepoRoot "frontend")
        try {
            Invoke-Step "frontend typecheck" { npm run typecheck }
            Invoke-Step "frontend lint" { npm run lint }
            Invoke-Step "frontend build" { npm run build }
        } finally {
            Pop-Location
        }
    }

    if ($E2E -or $All) {
        Push-Location (Join-Path $RepoRoot "frontend")
        try {
            $env:E2E_PYTHON = $Python
            Invoke-Step "playwright e2e" { npx playwright test }
        } finally {
            Pop-Location
        }
    }
} finally {
    Pop-Location
}

Write-Host "All local verification checks passed." -ForegroundColor Green
