# Dot-sourced by build.ps1 and publish.ps1: sets $python to an x64 Python 3.11.
# x64 matters: the MetaTrader5 package only exists for x64 Windows, also on ARM PCs.
# Order: $env:FOREX_INSIGHT_PYTHON, the per-user install, the all-users install,
# then "python" on PATH (skipping the Microsoft Store alias, which isn't Python).
$python = @(
    $env:FOREX_INSIGHT_PYTHON,
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    "$env:ProgramFiles\Python311\python.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $python) {
    $python = Get-Command python -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "*\WindowsApps\*" } |
        Select-Object -First 1 -ExpandProperty Source
}
if (-not $python) {
    throw "Python 3.11 (x64) not found: winget install Python.Python.3.11 --architecture x64"
}
"Using Python: $python"
