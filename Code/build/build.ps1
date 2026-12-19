# Builds the user installer:  ..\..\Installer\ForexInsight-Setup-<ver>.exe
# Temporary build files go to %TEMP%\ForexInsightBuild, so the project stays clean.
# PyInstaller logs to stderr, which Windows PowerShell treats as errors; rely on exit codes.
$ErrorActionPreference = "Continue"
$build = $PSScriptRoot                         # Code\build
$code = Split-Path $build -Parent              # Code
$work = Join-Path $env:TEMP "ForexInsightBuild"
. "$build\python.ps1"                          # sets $python (x64 Python 3.11)

& $python "$build\make_assets.py"
if ($LASTEXITCODE) { throw "asset generation failed" }

& $python -m PyInstaller --noconfirm --clean --windowed `
    --name ForexInsight `
    --icon "$code\assets\icon.ico" `
    --add-data "$code\assets;assets" `
    --paths "$code" `
    --distpath "$work\dist" `
    --workpath "$work\work" `
    --specpath "$work" `
    "$code\main.py"
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found (winget install JRSoftware.InnoSetup)" }

$version = & $python -c "import sys; sys.path.insert(0, r'$code'); from common import APP_VERSION; print(APP_VERSION)"
if ($LASTEXITCODE -or -not $version) { throw "could not read APP_VERSION" }

& $iscc "/DAppSource=$work\dist\ForexInsight" "/DAppVersion=$version" "$build\setup.iss"
if ($LASTEXITCODE) { throw "Inno Setup failed" }

Get-ChildItem "$code\..\Installer\*.exe" | ForEach-Object { "Built: $($_.FullName)  ($([math]::Round($_.Length / 1MB, 1)) MB)" }
