#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Окружение Coce Echo не найдено. Запустите .\scripts\install.ps1 из корня проекта.'
}

Push-Location -LiteralPath $root
try {
    & $python -m streamlit run app.py
    if ($LASTEXITCODE -ne 0) { throw "Streamlit завершился с кодом $LASTEXITCODE." }
} finally {
    Pop-Location
}
