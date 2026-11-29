#!/usr/bin/env python3
"""Usage: python make-version-json.py TallyEntryBridge-Setup.exe 1.0.2 [https://te.zotaro.xyz]
Writes version.json next to the installer. Upload BOTH files to <website>/bridge/ (for Next.js: public/bridge/)."""
import hashlib, json, sys, os
exe, ver = sys.argv[1], sys.argv[2]
site = (sys.argv[3] if len(sys.argv) > 3 else "https://te.zotaro.xyz").rstrip("/")
h = hashlib.sha256(open(exe, "rb").read()).hexdigest()
out = os.path.join(os.path.dirname(os.path.abspath(exe)), "version.json")
json.dump({"version": ver, "url": f"{site}/bridge/{os.path.basename(exe)}", "sha256": h}, open(out, "w"), indent=2)
print("wrote", out)
