TallyEntry Bridge installer build folder
========================================

This folder contains the custom installer source, the Bridge source code, and
the published Windows x64 files used to build the installer.

Quick build on Windows
----------------------
1. Ensure the .NET Framework C# compiler is
   available at %WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe.
   NSIS is optional on Windows; without it the script builds a self-extracting bootstrapper.
2. Install the .NET 10 SDK on the build PC.
3. Open PowerShell in this folder and run: .\build-installer.ps1
   The script publishes the .NET 6 Windows 8.1-compatible setup app, downloads
   Microsoft's Visual C++ 2015-2019 x64 Redistributable, verifies its
   Authenticode signature, and bundles it into the installer. If NSIS is not
   installed, it builds a self-extracting .NET Framework bootstrapper instead.
   The bundled prerequisite installs first; after you choose Install / Save
   and Connect in the Bridge app, the Bridge service and desktop shortcut are created.
4. The custom installer will be created at:
   TallyEntryBridge-Installer-Source\out\TallyEntryBridge-Setup.exe

To use another compatible self-contained Windows x64 publish folder, run:
.\build-installer.ps1 -Publish "D:\path\to\publish"
An existing signed redistributable can be supplied for offline rebuilds:
.\build-installer.ps1 -Publish "D:\path\to\publish" -VcRedist "D:\path\to\vc_redist.x64.exe"
To use a portable NSIS extraction instead of an installed copy, add
-Nsis "D:\path\to\makensis.exe".

The generated installer supports 64-bit Windows 8.1 and Windows 10. Windows 8.0
is not supported. The bundled .NET 6 runtime is out of Microsoft support; use
this combined legacy build only when Windows 8.1 compatibility is required.

The Linux/WSL script requires mcs and makensis to already be installed:
./build-installer.sh

Ready-to-run setup
------------------
ready-to-run\TallyEntryBridge-Setup.exe is an existing self-contained setup
application that can be used without building the custom NSIS installer.
See bridge-source\NEW-PC-SETUP.md for deployment and pairing instructions.

Source layout
-------------
TallyEntryBridge-Installer-Source\ contains the NSIS installer, tray manager
source, icons, manifest, and build metadata.
bridge-source\ contains the Bridge .NET solution source, tests, tools, and
service install scripts.
TallyEntryBridge-Installer-Source\TallyEntryBridge-ClientPackage\publish\
contains the self-contained Windows x64 files consumed by the NSIS build.

The included source and publish files are for x64 Windows. Build the installer
on a test PC and test installation and removal before production deployment.
