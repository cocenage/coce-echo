#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$checkVersion = 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)'

Push-Location -LiteralPath $root
try {
    if (-not (Test-Path -LiteralPath $python)) {
        $launcher = $null
        foreach ($candidate in @('py', 'python')) {
            if (-not (Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue)) {
                continue
            }
            $launcherArgs = @()
            if ($candidate -eq 'py') { $launcherArgs = @('-3.12') }
            & $candidate @launcherArgs -c $checkVersion
            if ($LASTEXITCODE -eq 0) {
                $launcher = $candidate
                break
            }
        }
        if (-not $launcher) { throw 'Install Python 3.12 for Windows and rerun setup.' }
        & $launcher @launcherArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
    }
    & $python -c $checkVersion
    if ($LASTEXITCODE -ne 0) { throw 'The existing .venv requires Python 3.12.' }
    & $python -m pip install --disable-pip-version-check -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check the pip output above.' }
    & $python -c "from coce_echo.media.engine import executable; import sys; sys.exit(0 if executable() else 1)"
    if ($LASTEXITCODE -ne 0) {
        Write-Warning 'Media needs ExifTool for metadata and processing. Install the Windows bundle and set PATH or COCE_ECHO_EXIFTOOL. See README.md.'
    }
    Write-Host 'Coce Echo is ready. Run .\scripts\run.ps1'
} finally {
    Pop-Location
}
