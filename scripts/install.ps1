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
            try {
                & $candidate @launcherArgs -c $checkVersion
                $candidateExitCode = $LASTEXITCODE
            } catch {
                # Windows app execution aliases may exist on PATH but fail to launch.
                $candidateExitCode = 1
            }
            if ($candidateExitCode -eq 0) {
                $launcher = $candidate
                break
            }
        }
        if (-not $launcher) {
            throw 'Python 3.12 not found. Install 64-bit Python 3.12, add it to PATH and rerun scripts/install.ps1.'
        }
        & $launcher @launcherArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create .venv. Check write permissions in the project directory.' }
    }
    & $python -c $checkVersion
    if ($LASTEXITCODE -ne 0) { throw 'The existing .venv requires Python 3.12. Check its path before recreating only .venv.' }
    & $python -m pip install --disable-pip-version-check -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check pip output and internet access, then rerun scripts/install.ps1.' }
    & $python -c "from coce_echo.media.engine import executable; import sys; sys.exit(0 if executable() else 1)"
    if ($LASTEXITCODE -ne 0) {
        Write-Warning 'ExifTool not found. Coce Echo can start, but Media metadata and photo processing are unavailable. Install the official bundle and set PATH or COCE_ECHO_EXIFTOOL. See README.md.'
    }
    Write-Host 'Coce Echo is ready. Run scripts/run.ps1'
} finally {
    Pop-Location
}

# The optional ExifTool probe is allowed to return 1 when ExifTool is absent.
# That warning must not make a successful application installation look failed.
$global:LASTEXITCODE = 0
