# Updates this PC's own installed copy from the newest built installer,
# the same way an automatic update does: stop the app, install silently
# over it (settings kept), and the installer starts the new version.
# It goes where the app is installed now; -Dir puts it somewhere else.
#
#   powershell -ExecutionPolicy Bypass -File Code\build\reinstall.ps1
#
# Run build.ps1 first. Run this outside sandboxed shells: the installer writes
# to the user's registry and Start menu.
param([string]$Dir)
$ErrorActionPreference = "Stop"
if (-not $Dir) {                               # the folder the last setup registered (AppId in setup.iss)
    $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{23DBC026-4D4C-46E9-93C1-268A5E412AD0}_is1"
    $Dir = (Get-ItemProperty $key -ErrorAction SilentlyContinue).InstallLocation
}
if (-not $Dir) { $Dir = Join-Path $env:LOCALAPPDATA "Programs\Forex Insight" }
$Dir = $Dir.TrimEnd("\")                       # a \ before the closing quote of /DIR would escape it
$build = $PSScriptRoot
$code = Split-Path $build -Parent
. "$build\python.ps1"                          # sets $python (x64 Python 3.11)

$version = & $python -c "import sys; sys.path.insert(0, r'$code'); from common import APP_VERSION; print(APP_VERSION)"
if ($LASTEXITCODE -or -not $version) { throw "could not read APP_VERSION" }
$setup = Join-Path (Split-Path $code -Parent) "Installer\ForexInsight-Setup-$version.exe"
if (-not (Test-Path $setup)) { throw "$setup not found: run build.ps1 first" }

Get-Process ForexInsight -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 800                  # let it release its files and mutex

# Wait for the installer only: Start-Process -Wait would also wait for the
# app the installer launches when it finishes, and never return.
$p = Start-Process $setup -PassThru -ArgumentList @(
    "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/DIR=`"$Dir`"")
$p.WaitForExit()
if ($p.ExitCode) { throw "setup failed with exit code $($p.ExitCode)" }

$exe = Join-Path $Dir "ForexInsight.exe"
"Installed Forex Insight $version into $Dir ($((Get-Item $exe).LastWriteTime))"
