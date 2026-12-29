<#
.SYNOPSIS
  Builds dist\LumiControl\LumiControl.exe (one-folder build).
.PARAMETER Python
  Path to python.exe 3.12. By default the "py -3.12" launcher is used.
.PARAMETER SkipTests
  Do not run the automated tests before packaging.
#>
param([string]$Python = "", [switch]$SkipTests)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Step([string]$Name, [scriptblock]$Action) {
    Write-Host "== $Name"
    & $Action
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}

$venv = ".venv\Scripts\python.exe"
if (-not (Test-Path $venv)) {
    Invoke-Step "Create virtual environment" {
        if ($Python) { & $Python -m venv .venv } else { py -3.12 -m venv .venv }
    }
}
Invoke-Step "Install pinned dependencies" { & $venv -m pip install --disable-pip-version-check -q -r requirements-dev.txt }
if (-not $SkipTests) { Invoke-Step "Run tests" { & $venv -m pytest -q } }
Invoke-Step "Create icon" { & $venv tools\make_icon.py }
Invoke-Step "Package" { & $venv -m PyInstaller --noconfirm --clean --log-level WARN LumiControl.spec }
Write-Host "Done: $PSScriptRoot\dist\LumiControl\LumiControl.exe"
