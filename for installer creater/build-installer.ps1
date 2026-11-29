# Build the custom NSIS installer from this handoff folder.
param([string]$Publish, [string]$VcRedist, [string]$Nsis)
$ErrorActionPreference = "Stop"
$source = Join-Path $PSScriptRoot "TallyEntryBridge-Installer-Source"
if (-not [string]::IsNullOrWhiteSpace($Publish) -and -not [System.IO.Path]::IsPathRooted($Publish)) {
    $Publish = Join-Path $PSScriptRoot $Publish
}
if ([string]::IsNullOrWhiteSpace($Publish)) {
    $Publish = Join-Path $env:TEMP "TallyEntryBridge-net6-publish"
    $project = Join-Path $PSScriptRoot "..\bridge\src\TallyEntry.Bridge.Service\TallyEntry.Bridge.Service.csproj"
    if (-not (Test-Path $project)) {
        $project = Join-Path $PSScriptRoot "bridge-source\src\TallyEntry.Bridge.Service\TallyEntry.Bridge.Service.csproj"
    }
    if (-not (Test-Path $project)) { throw "Bridge project not found: $project" }
    & dotnet publish $project --configuration Release --framework net6.0-windows --runtime win-x64 `
        --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true `
        "-p:ApplicationIcon=$source\assets\app.ico" `
        --output $Publish
    if ($LASTEXITCODE) { throw "dotnet publish failed" }
    Copy-Item (Join-Path (Split-Path $project) "appsettings.json") (Join-Path $Publish "appsettings.json") -Force
}
$appIcon = Join-Path $source "assets\app.ico"
$Publish = (Resolve-Path $Publish).Path
$temporaryRedist = $false
if ([string]::IsNullOrWhiteSpace($VcRedist)) {
    $VcRedist = Join-Path $env:TEMP "TallyEntry-vc_redist.x64.exe"
    Invoke-WebRequest "https://aka.ms/vs/16/release/vc_redist.x64.exe" -OutFile $VcRedist
    $temporaryRedist = $true
} elseif (-not [System.IO.Path]::IsPathRooted($VcRedist)) {
    $VcRedist = Join-Path $PSScriptRoot $VcRedist
}
$VcRedist = (Resolve-Path $VcRedist).Path
$signature = Get-AuthenticodeSignature $VcRedist
if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notlike "*Microsoft*") {
    throw "The Visual C++ Redistributable is not validly signed by Microsoft."
}
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { throw ".NET Framework C# compiler not found: $csc" }
if (-not (Test-Path (Join-Path $Publish "TallyEntryBridge-Setup.exe"))) {
    throw "The published Bridge executable is missing from '$Publish'."
}
if (-not (Test-Path (Join-Path $Publish "appsettings.json"))) {
    throw "The published appsettings.json is missing from '$Publish'."
}
if (-not [string]::IsNullOrWhiteSpace($Nsis)) {
    if (-not [System.IO.Path]::IsPathRooted($Nsis)) { $Nsis = Join-Path $PSScriptRoot $Nsis }
    $nsis = (Resolve-Path $Nsis).Path
} else {
    $nsis = @(
        (Join-Path ${env:ProgramFiles(x86)} "NSIS\makensis.exe"),
        (Join-Path $env:ProgramFiles "NSIS\makensis.exe"),
        (Get-Command makensis.exe -ErrorAction SilentlyContinue).Source
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
}

try {
    if (-not $nsis) {
        $out = Join-Path $source "out\TallyEntryBridge-Setup.exe"
        $bridgeExe = Join-Path $Publish "TallyEntryBridge-Setup.exe"
        $settings = Join-Path $Publish "appsettings.json"
        New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
        & $csc /nologo /target:winexe /platform:x64 "/out:$out" `
            "/win32manifest:$PSScriptRoot\bootstrapper\app.manifest" `
            "/win32icon:$source\assets\app.ico" `
            /reference:System.Windows.Forms.dll `
            "/resource:$VcRedist,vc_redist.x64.exe" `
            "/resource:$bridgeExe,TallyEntryBridge-Setup.exe" `
            "/resource:$settings,appsettings.json" `
            (Join-Path $PSScriptRoot "bootstrapper\Program.cs")
        if ($LASTEXITCODE) { throw "Legacy bootstrapper compilation failed" }
        Get-Item $out
    } else {
        Push-Location $source
        try {
            Remove-Item stage, out -Recurse -Force -ErrorAction SilentlyContinue
            New-Item -ItemType Directory stage, out | Out-Null

            & $csc /nologo /target:winexe /out:stage\TallyEntry.Bridge.Manager.exe /win32icon:assets\app.ico /win32manifest:assets\app.manifest `
              /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.ServiceProcess.dll /r:System.Web.Extensions.dll manager\Logic.cs manager\Main.cs
            if ($LASTEXITCODE) { throw "csc failed" }

            Copy-Item (Join-Path $Publish "*") stage -Recurse -Force
            Remove-Item stage\appsettings.json, stage\*.pdb -ErrorAction SilentlyContinue
            Move-Item stage\TallyEntryBridge-Setup.exe stage\TallyEntry.Bridge.Service.exe -Force
            Copy-Item assets\app.ico stage\

            & $nsis /V2 "/DVCREDIST=$($VcRedist.Replace('\', '/'))" installer.nsi
            if ($LASTEXITCODE) { throw "makensis failed" }
            Get-Item out\TallyEntryBridge-Setup.exe
        } finally {
            Pop-Location
        }
    }
} finally {
    if ($temporaryRedist -and (Test-Path $VcRedist)) {
        Remove-Item $VcRedist -Force
    }
}
