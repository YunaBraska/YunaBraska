"""Check built public pages and report local Store gaps, not Apple's live record."""
from pathlib import Path
import re
import subprocess

missing = False
for page in ("index", "documentation", "install", "privacy"):
    path = Path("_site", page + ".html")
    if not path.is_file() or not path.stat().st_size:
        missing = True
        print(f"::error::Missing product page: {path}")

listing = Path("docs/app-store/metadata.md")
if listing.is_file():
    text = listing.read_text(encoding="utf-8")
    fields = dict(re.findall(r"^\| ([^|\n]+) \| `([^|\s`]+)` \|$", text, re.M))
    for field in ("Bundle ID", "Support URL", "Marketing URL", "Privacy URL"):
        if not fields.get(field) or (field.endswith("URL") and not fields[field].startswith("https://")):
            print(f"::warning file={listing}::Check {field}")
    for field in ("Name", "Subtitle", "Keywords", "Description"):
        values = re.findall(rf"^\*\*{field}(?: \([^)]+\))?:\*\*\s*([^\n]*)", text, re.M)
        if not values or any(not v or v.startswith(("#", "**", "- ")) for v in values):
            print(f"::warning file={listing}::Check {field}")

    # https://developer.apple.com/help/app-store-connect/reference/screenshot-specifications/
    sizes = {"Mac": {(1280, 800), (1440, 900), (2560, 1600), (2880, 1800)}}
    if Path("scripts/package-ios-app-store.sh").is_file() or "iOS):**" in text:
        sizes["iPhone"] = {(1260, 2736), (1290, 2796), (1320, 2868), (1284, 2778), (1242, 2688)}
        sizes["iPad"] = {(2064, 2752), (2048, 2732)}
    for device, allowed in sizes.items():
        folder = listing.parent / "screenshots" / device.lower() / "en-US"
        for image in folder.glob("*"):
            if not image.is_file() or image.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                continue
            info = subprocess.check_output(["file", "-b", image], text=True)
            # JPEG metadata may list the print density before the pixel dimensions.
            dimensions = re.findall(r"\b(\d{3,5}) *x *(\d{3,5})\b", info)
            if info.startswith(("PNG image", "JPEG image")) and dimensions:
                size = tuple(map(int, dimensions[-1]))
                if size in allowed or (device != "Mac" and size[::-1] in allowed):
                    break
        else:
            print(f"::warning file={listing}::No {device} screenshot with accepted dimensions in {folder}")

raise SystemExit(missing)
