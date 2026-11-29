#Requires -RunAsAdministrator
# UNTESTED draft: written without a Windows machine. Review and try it on a test PC before relying on it.
param(
    [string]$InstallDir  = "$env:ProgramFiles\TallyEntry\Bridge",
    [string]$DataDir     = "$env:ProgramData\TallyEntry\Bridge",
    [string]$ServiceName = "TallyEntryBridge",
    [string]$PublishDir
)
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($PublishDir)) {
    $repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
    $PublishDir = Join-Path $repoRoot "bridge\artifacts\bridge-publish-current"
}
if (-not (Test-Path (Join-Path $PublishDir "TallyEntryBridge-Setup.exe"))) {
    throw "Not found: $(Join-Path $PublishDir 'TallyEntryBridge-Setup.exe'). Publish the setup app first."
}
if (Get-Service $ServiceName -ErrorAction SilentlyContinue) {
    throw "Service '$ServiceName' is already installed. Stop it and update it using a dedicated upgrade procedure."
}

$ErrorActionPreference = "Stop"
$null = New-Item -ItemType Directory -Force -Path $InstallDir
foreach ($file in Get-ChildItem -LiteralPath $PublishDir -File) {
    $destination = Join-Path $InstallDir $file.Name
    if ($file.Name -eq "appsettings.json" -and (Test-Path $destination)) { continue }
    Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
}
$exe = Join-Path $InstallDir "TallyEntryBridge-Setup.exe"

# Delayed automatic start, runs as a per-service virtual account (no password, no network identity needed: Tally is plain HTTP on the LAN).
sc.exe create $ServiceName binPath= "`"$exe`"" start= delayed-auto obj= "NT SERVICE\$ServiceName" DisplayName= "TallyEntry Bridge" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not create Windows service '$ServiceName' (sc.exe exit code $LASTEXITCODE)." }
sc.exe description $ServiceName "Connects TallyEntry to TallyPrime / Tally.ERP 9 over the local network." | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not set the service description (sc.exe exit code $LASTEXITCODE)." }
# Restart after crashes: 5 s, 30 s, then 60 s; failure counter resets after a day.
sc.exe failure $ServiceName reset= 86400 actions= restart/5000/restart/30000/restart/60000 | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not configure service recovery (sc.exe exit code $LASTEXITCODE)." }

# Job store, outbox, encrypted device credentials and their key live here: only SYSTEM, Administrators and the service may touch them.
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
icacls $DataDir /inheritance:r /grant:r "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" "NT SERVICE\${ServiceName}:(OI)(CI)M" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not set permissions on '$DataDir' (icacls exit code $LASTEXITCODE)." }

Write-Host "Installed '$ServiceName' (not started). Next:"
Write-Host "  1. Edit $InstallDir\appsettings.json: approved Tally host/port and company assignments."
Write-Host "  2. Set the one-time pairing code (TallyEntryBridge__PairingCode) from the TallyEntry web app."
Write-Host "  3. Start-Service $ServiceName, then watch Event Viewer / logs."
