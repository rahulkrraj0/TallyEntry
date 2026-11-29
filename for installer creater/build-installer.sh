#!/usr/bin/env bash
# Build the custom NSIS installer from this handoff folder.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SOURCE="$ROOT/TallyEntryBridge-Installer-Source"
PUBLISH="${1:-$SOURCE/TallyEntryBridge-ClientPackage/publish}"
if [[ "$PUBLISH" != /* ]]; then PUBLISH="$ROOT/$PUBLISH"; fi
for tool in mcs makensis; do
  command -v "$tool" >/dev/null || { echo "Missing required tool: $tool" >&2; exit 1; }
done
[[ -f "$PUBLISH/TallyEntryBridge-Setup.exe" ]] || { echo "Missing published Bridge executable: $PUBLISH/TallyEntryBridge-Setup.exe" >&2; exit 1; }
cd "$SOURCE"
mkdir -p stage out
rm -f stage/*
mcs -target:winexe -out:stage/TallyEntry.Bridge.Manager.exe -win32icon:assets/app.ico -win32manifest:assets/app.manifest \
  -r:System.Windows.Forms.dll -r:System.Drawing.dll -r:System.ServiceProcess.dll -r:System.Web.Extensions.dll manager/Logic.cs manager/Main.cs
cp -r "$PUBLISH"/. stage/
rm -f stage/*.pdb stage/appsettings.json
mv stage/TallyEntryBridge-Setup.exe stage/TallyEntry.Bridge.Service.exe
cp assets/app.ico stage/
makensis -V2 installer.nsi
ls -lh out/TallyEntryBridge-Setup.exe
