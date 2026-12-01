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
            throw 'Python 3.12 не найден. Установите 64-разрядный Python 3.12 для Windows, добавьте его в PATH и повторите запуск .\scripts\install.ps1.'
        }
        & $launcher @launcherArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Не удалось создать виртуальное окружение .venv. Проверьте права на запись в папку проекта.' }
    }
    & $python -c $checkVersion
    if ($LASTEXITCODE -ne 0) { throw 'В .venv установлена другая версия Python. Удалите только .venv после проверки пути и повторите установку с Python 3.12.' }
    & $python -m pip install --disable-pip-version-check -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить зависимости. Проверьте вывод pip, подключение к интернету и повторите запуск .\scripts\install.ps1.' }
    & $python -c "from coce_echo.media.engine import executable; import sys; sys.exit(0 if executable() else 1)"
    if ($LASTEXITCODE -ne 0) {
        Write-Warning 'ExifTool не найден. Coce Echo запустится, но чтение и запись метаданных и обработка фотографий Media будут недоступны. Установите официальный комплект и задайте PATH или COCE_ECHO_EXIFTOOL; подробности — в README.md.'
    }
    Write-Host 'Coce Echo готов. Запустите .\scripts\run.ps1'
} finally {
    Pop-Location
}

# The optional ExifTool probe is allowed to return 1 when ExifTool is absent.
# That warning must not make a successful application installation look failed.
$global:LASTEXITCODE = 0
