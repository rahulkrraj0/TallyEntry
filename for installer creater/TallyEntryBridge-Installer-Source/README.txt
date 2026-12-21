TallyEntry Bridge installer - source
=====================================
Build the custom NSIS installer from the parent handoff folder:
  Windows: .\build-installer.ps1
  Linux/WSL: ./build-installer.sh

The build requires NSIS, the platform's C# compiler prerequisites, and the .NET
10 SDK. The Windows script publishes the .NET 6 self-contained app, downloads
the Microsoft Visual C++ 2015-2019 x64 Redistributable, verifies its
Authenticode signature, and bundles it into the installer. It accepts -Publish
and -VcRedist to use local files for an offline rebuild, and -Nsis to use a
portable NSIS makensis.exe. If NSIS is unavailable, the Windows build creates a
self-extracting .NET Framework bootstrapper instead.
The installer is written to out/TallyEntryBridge-Setup.exe.
The Bridge service and manager are installed under the 64-bit Program Files
folder at TallyEntry\Bridge. The NSIS installer creates desktop and Start menu
shortcuts. With the bootstrapper fallback, saving the Bridge settings creates
a desktop shortcut to the installed manager.
The installer supports 64-bit Windows 8.1 and Windows 10. Windows 8.0 is not
supported. It uses .NET 6, which is out of Microsoft support; use this combined
legacy build only when Windows 8.1 compatibility is required.

Silent install: TallyEntryBridge-Setup.exe /S /CLOUD=https://api.tallyentry.com /HOST=127.0.0.1 /PORT=9000 /DEVICE=PC-01 /CODE=XXXX

Automatic updates
-----------------
The Manager checks <website>/bridge/version.json at start (after 1 min) and every 6 hours.
Publish an update: bump the version in installer.nsi (VIProductVersion/DisplayVersion) and Updater.CurrentVersion in manager/Logic.cs,
rebuild, run  python make-version-json.py TallyEntryBridge-Setup.exe <new version>,
then upload the .exe and version.json to the website's /bridge/ folder.
The installer runs silently, keeps appsettings.json, restarts the service and the tray app.
