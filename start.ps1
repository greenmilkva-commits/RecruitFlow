param(
    [switch]$Demo,
    [switch]$Install,
    [ValidateRange(1024,65535)][int]$Port = 8000
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExecutable = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw 'Virtual environment not found. Run: py -3.14 -m venv .venv'
}
if ($Install) {
    & $pythonExecutable -X utf8 -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
& $pythonExecutable -X utf8 -c 'import fastapi, uvicorn, jinja2, aiosqlite, telethon, multipart, itsdangerous'
if ($LASTEXITCODE -ne 0) { throw 'Dependencies missing. Run: .\start.ps1 -Install -Demo' }
$launchArgs = @('-X', 'utf8', '-u', '-m', 'recruitflow', '--port', "$Port")
if ($Demo) { $launchArgs += '--demo' }
Write-Host "RecruitFlow: http://127.0.0.1:$Port"
Write-Host 'Telegram is OFF. Press Ctrl+C to stop.'
& $pythonExecutable @launchArgs
exit $LASTEXITCODE
