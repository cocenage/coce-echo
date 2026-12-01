#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Coce Echo environment not found. Run scripts/install.ps1 from the project directory.'
}

Push-Location -LiteralPath $root
try {
    & $python -m streamlit run app.py
    if ($LASTEXITCODE -ne 0) { throw "Streamlit exited with code $LASTEXITCODE." }
} finally {
    Pop-Location
}
