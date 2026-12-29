<#
.SYNOPSIS
  Runs LumiControl from source. Use -Mock for simulated devices.
#>
param([switch]$Mock, [string]$Python = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$venv = ".venv\Scripts\python.exe"
if (-not (Test-Path $venv)) {
    if ($Python) { & $Python -m venv .venv } else { py -3.12 -m venv .venv }
    if ($LASTEXITCODE -ne 0) { throw "Python 3.12 is required." }
    & $venv -m pip install --disable-pip-version-check -q -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Installing dependencies failed." }
}
if ($Mock) { & $venv main.py --mock } else { & $venv main.py }
