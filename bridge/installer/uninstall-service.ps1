#Requires -RunAsAdministrator
# UNTESTED draft (see install-service.ps1).
param([string]$ServiceName = "TallyEntryBridge", [string]$DataDir = "$env:ProgramData\TallyEntry\Bridge", [switch]$RemoveData)
$ErrorActionPreference = "Stop"
if (Get-Service $ServiceName -ErrorAction SilentlyContinue) {
    Stop-Service $ServiceName -ErrorAction SilentlyContinue
    sc.exe delete $ServiceName | Out-Null
}
if ($RemoveData) { Remove-Item -Recurse -Force $DataDir -ErrorAction SilentlyContinue }
else { Write-Host "Kept $DataDir (pending jobs and device credentials). Use -RemoveData to delete it." }
