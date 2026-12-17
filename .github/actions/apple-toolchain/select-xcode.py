"""Print the newest installed release for this job without switching the system Xcode."""
from pathlib import Path
import plistlib
import re
import sys


installed = {}
for path in sys.argv[1:]:
    try:
        developer = Path(path).resolve(strict=True)
        if "\n" in str(developer) or "\r" in str(developer) or not (developer / "usr/bin/xcodebuild").is_file():
            continue
        contents = developer.parent
        # A released build can still live in a folder named Release_Candidate.
        license_info = plistlib.loads((contents / "Resources/LicenseInfo.plist").read_bytes())
        if license_info.get("licenseType") != "GM":
            continue
        version = plistlib.loads((contents / "version.plist").read_bytes())["CFBundleShortVersionString"]
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
            installed.setdefault(tuple(map(int, version.split("."))), developer)
    except (OSError, RuntimeError, KeyError, TypeError, plistlib.InvalidFileException):
        continue

if not installed:
    sys.exit("Install a stable Xcode before starting this build.")
print(installed[max(installed)])
