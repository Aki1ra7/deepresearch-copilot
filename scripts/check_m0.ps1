$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Project virtual environment not found: $python"
}

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)]
        [scriptblock]$Command,
        [Parameter(Mandatory = $true)]
        [string]$Name
    )

    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
}

Push-Location $projectRoot
try {
    Invoke-Checked { & $python -m pip check } "Python dependency check"
    Invoke-Checked { & $python -m pytest -q } "Backend tests"
    Invoke-Checked { & $python -m ruff check app tests scripts } "Ruff check"

    Push-Location (Join-Path $projectRoot "frontend")
    try {
        Invoke-Checked { pnpm.cmd run build } "Frontend production build"
    }
    finally {
        Pop-Location
    }
}
finally {
    Pop-Location
}
