# Releases an update to every installed copy.
#
#   1. Bump APP_VERSION in Code\common.py.
#   2. powershell -ExecutionPolicy Bypass -File Code\build\publish.ps1 -Notes "What changed" `
#          -Server ubuntu@<server-ip> -Key C:\path\to\aws-key.pem
#
# Builds the installer, writes Installer\latest.json and uploads both to the web
# server. Installed apps pick the update up within a few hours (or right away
# via "Check for updates" in their right-click menu).
# Without -Server it only builds and writes the files, for uploading by hand.
param(
    [string]$Notes = "",
    [string]$Server = "",                       # e.g. ubuntu@13.234.56.78
    [string]$Key = "",                          # AWS .pem key for ssh/scp
    [string]$RemoteDir = "/var/www/downloads",  # served at https://www.mustajabsolutions.com/download/
    [string]$BaseUrl = "https://www.mustajabsolutions.com/download",
    [switch]$SkipBuild
)
$ErrorActionPreference = "Stop"
$build = $PSScriptRoot
$code = Split-Path $build -Parent
$out = Join-Path (Split-Path $code -Parent) "Installer"

. "$build\python.ps1"                          # sets $python (x64 Python 3.11)
$version = & $python -c "import sys; sys.path.insert(0, r'$code'); from common import APP_VERSION; print(APP_VERSION)"
if ($LASTEXITCODE -or -not $version) { throw "could not read APP_VERSION" }

if (-not $SkipBuild) {
    & powershell -ExecutionPolicy Bypass -File "$build\build.ps1"
    if ($LASTEXITCODE) { throw "build failed" }
}

$name = "ForexInsight-Setup-$version.exe"
$exe = Join-Path $out $name
if (-not (Test-Path $exe)) { throw "$exe not found (build first or drop -SkipBuild)" }

# Same file under a fixed name, for the website's Download button.
$stable = Join-Path $out "ForexInsight-Setup.exe"
Copy-Item $exe $stable -Force

$sha = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
$manifest = [ordered]@{
    version   = $version
    url       = "$BaseUrl/$name"
    sha256    = $sha
    notes     = $Notes
    published = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
} | ConvertTo-Json
$json = Join-Path $out "latest.json"
[IO.File]::WriteAllText($json, $manifest, (New-Object Text.UTF8Encoding($false)))  # no BOM
"Wrote $json"
$manifest

if ($Server) {
    $sshArgs = @("-o", "StrictHostKeyChecking=accept-new")
    if ($Key) { $sshArgs += @("-i", $Key) }
    # Installer first, manifest last: apps never see a version whose file isn't there yet.
    & scp @sshArgs $exe $stable "${Server}:$RemoteDir/"
    if ($LASTEXITCODE) { throw "upload of the installer failed" }
    & scp @sshArgs $json "${Server}:$RemoteDir/latest.json"
    if ($LASTEXITCODE) { throw "upload of latest.json failed" }

    $live = Invoke-RestMethod "$BaseUrl/latest.json" -Headers @{ "Cache-Control" = "no-cache" }
    if ($live.version -ne $version -or $live.sha256 -ne $sha) {
        throw "uploaded, but $BaseUrl/latest.json still serves $($live.version); check the nginx config"
    }
    "Published $version - live at $BaseUrl/latest.json"
} else {
    "Upload these to $RemoteDir on the server (installer first, latest.json last):"
    "  $exe"
    "  $stable"
    "  $json"
}
