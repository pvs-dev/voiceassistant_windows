<#
.SYNOPSIS
    Builds the Voice Assistant Windows installer end to end.

.DESCRIPTION
    1. Reads APP_VERSION from config.py so there is a single source of truth.
    2. Runs PyInstaller (onedir) unless -SkipBuild is given.
    3. Compiles installer\VoiceAssistant.iss with Inno Setup.

    Output lands in dist_installer\VoiceAssistant-<version>-setup.exe.

.PARAMETER SkipBuild
    Reuse the existing dist\VoiceAssistant folder instead of rebuilding it.
    Useful when only the installer script changed — the PyInstaller step is
    the slow one.

.PARAMETER BumpPatch
    Increment the last component of APP_VERSION in config.py before building.
    Upgrades hinge on the version going up, so this is the easy thing to forget.

.EXAMPLE
    .\build_installer.ps1
    .\build_installer.ps1 -BumpPatch
    .\build_installer.ps1 -SkipBuild
#>
[CmdletBinding()]
param(
    [switch]$SkipBuild,
    [switch]$BumpPatch
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$distApp = Join-Path $root 'dist\VoiceAssistant'
$iss = Join-Path $root 'installer\VoiceAssistant.iss'
$outDir = Join-Path $root 'dist_installer'

function Write-Step($text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }

# Prefer the project venv over whatever `python` happens to be on PATH. Building
# from an unrelated interpreter silently bundles its site-packages — that is how
# a build once shipped boto3 and grew the payload by ~400 MB.
$venvPython = Join-Path $root 'venv\Scripts\python.exe'
if (Test-Path $venvPython) {
    $python = $venvPython
} else {
    $python = (Get-Command python -ErrorAction Stop).Source
    Write-Warning "No venv found at $venvPython — building with $python. Create one from requirements.txt for a lean build."
}
Write-Host "Python: $python"

# ── version ──────────────────────────────────────────────────────────────
Write-Step 'Reading version'
$configPath = Join-Path $root 'config.py'

function Get-AppVersion {
    $v = & $python -c "import sys; sys.path.insert(0, r'$root'); from config import APP_VERSION; print(APP_VERSION)"
    if (-not $?) { throw 'Could not read APP_VERSION from config.py' }
    return $v.Trim()
}

$version = Get-AppVersion
if ($version -notmatch '^\d+(\.\d+){1,3}$') {
    throw "APP_VERSION must look like 2.0 or 2.0.1, got '$version'"
}

if ($BumpPatch) {
    $parts = $version.Split('.')
    $parts[-1] = [string]([int]$parts[-1] + 1)
    $bumped = $parts -join '.'
    # Explicit UTF-8 both ways. Get-Content/Set-Content would decode this
    # BOM-less UTF-8 file as ANSI and write back mojibake, mangling every
    # non-ASCII character in the source comments.
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $text = [System.IO.File]::ReadAllText($configPath, [System.Text.Encoding]::UTF8)
    $updated = $text -replace ('(?m)^APP_VERSION\s*=\s*"' + [regex]::Escape($version) + '"'), "APP_VERSION = `"$bumped`""
    if ($updated -eq $text) { throw "Could not rewrite APP_VERSION in $configPath" }
    [System.IO.File]::WriteAllText($configPath, $updated, $utf8NoBom)
    Write-Host "Version bumped: $version -> $bumped"
    $version = $bumped
}
Write-Host "Version: $version"

# ── locate Inno Setup ────────────────────────────────────────────────────
Write-Step 'Locating Inno Setup'
$iscc = $null
$candidates = @(
    (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
)
foreach ($c in $candidates) {
    if ($c -and (Test-Path $c)) { $iscc = $c; break }
}
if (-not $iscc) {
    throw @"
Inno Setup 6 was not found. Install it, then re-run this script:

    winget install --id JRSoftware.InnoSetup --source winget

or download it from https://jrsoftware.org/isdl.php
"@
}
Write-Host "ISCC: $iscc"

# ── PyInstaller ──────────────────────────────────────────────────────────
if ($SkipBuild) {
    Write-Step 'Skipping PyInstaller (-SkipBuild)'
    if (-not (Test-Path $distApp)) { throw "No existing build at $distApp — run without -SkipBuild first." }
} else {
    Write-Step 'Building the app with PyInstaller'
    & $python -m PyInstaller (Join-Path $root 'VoiceAssistant.spec') --noconfirm --distpath (Join-Path $root 'dist') --workpath (Join-Path $root 'build')
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path (Join-Path $distApp 'VoiceAssistant.exe'))) {
    throw "VoiceAssistant.exe is missing from $distApp"
}
$payload = (Get-ChildItem $distApp -Recurse -File | Measure-Object -Property Length -Sum).Sum
Write-Host ("Payload: {0:N0} MB" -f ($payload / 1MB))

# ── Inno Setup ───────────────────────────────────────────────────────────
Write-Step 'Compiling the installer'
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
& $iscc "/DAppVersion=$version" $iss
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }

$setup = Join-Path $outDir "VoiceAssistant-$version-setup.exe"
if (-not (Test-Path $setup)) { throw "Expected installer not found at $setup" }

Write-Step 'Done'
$size = (Get-Item $setup).Length
Write-Host ("{0}  ({1:N0} MB)" -f $setup, ($size / 1MB)) -ForegroundColor Green
Write-Host 'Run the same installer again after bumping APP_VERSION to upgrade in place.'
