# j4pro code installer for Windows.
#
#   irm https://github.com/j4pro/j4pro-code/releases/latest/download/install.ps1 | iex
#
# Options (environment variables):
#   $env:J4PRO_VERSION = "v0.1.0"   install a specific release instead of the latest
#   $env:J4PRO_INSTALL_DIR = "…"    where the app goes (default: %LOCALAPPDATA%\j4pro)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Repo = if ($env:J4PRO_REPO) { $env:J4PRO_REPO } else { "j4pro/j4pro-code" }
$Version = if ($env:J4PRO_VERSION) { $env:J4PRO_VERSION } else { "latest" }
$InstallDir = if ($env:J4PRO_INSTALL_DIR) { $env:J4PRO_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA "j4pro" }

function Info($m) { Write-Host "[*] " -ForegroundColor Blue -NoNewline; Write-Host $m }
function Ok($m) { Write-Host "[+] " -ForegroundColor Green -NoNewline; Write-Host $m }

$arch = $env:PROCESSOR_ARCHITECTURE
if ($arch -ne "AMD64" -and $arch -ne "ARM64") { throw "unsupported CPU: $arch" }
# ARM64 Windows runs the x64 build through emulation
$asset = "j4pro-windows-x64.zip"
$base = if ($Version -eq "latest") { "https://github.com/$Repo/releases/latest/download" }
        else { "https://github.com/$Repo/releases/download/$Version" }

Write-Host ""
Write-Host "┌──(" -ForegroundColor Blue -NoNewline; Write-Host "j4pro" -ForegroundColor Red -NoNewline
Write-Host "㉿install)-[windows]" -ForegroundColor Blue

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("j4pro-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    Info "Downloading $asset ($Version)"
    Invoke-WebRequest "$base/$asset" -OutFile (Join-Path $tmp $asset) -UseBasicParsing
    Invoke-WebRequest "$base/$asset.sha256" -OutFile (Join-Path $tmp "$asset.sha256") -UseBasicParsing

    $expected = ((Get-Content (Join-Path $tmp "$asset.sha256")) -split '\s+')[0].ToLower()
    $actual = (Get-FileHash (Join-Path $tmp $asset) -Algorithm SHA256).Hash.ToLower()
    if ($expected -ne $actual) { throw "checksum mismatch (expected $expected, got $actual)" }
    Ok "Checksum verified"

    Info "Installing to $InstallDir"
    Expand-Archive (Join-Path $tmp $asset) -DestinationPath $tmp -Force
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    $target = Join-Path $InstallDir "j4pro"
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    Move-Item (Join-Path $tmp "j4pro") $target
} finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not (($userPath -split ';') -contains $target)) {
    [Environment]::SetEnvironmentVariable("Path", "$target;$userPath", "User")
    Ok "Added $target to your PATH (open a new terminal to use it)"
}
$env:Path = "$target;$env:Path"
Ok ("Installed " + (& (Join-Path $target "j4pro.exe") --version))
Write-Host ""
Write-Host "└─$ " -ForegroundColor Blue -NoNewline; Write-Host "j4pro" -NoNewline; Write-Host "  to start in any project folder" -ForegroundColor DarkGray
Write-Host ""
