"""Check built public pages and report local Store gaps, not Apple's live record."""
from html.parser import HTMLParser
from pathlib import Path
import re
import subprocess
import sys


class PageLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = set()
        self.ids = set()
        self.errors = set()

    def handle_starttag(self, tag, attrs):
        link = dict(attrs)
        if anchor := link.get("id"):
            if anchor in self.ids:
                self.errors.add("Duplicate download page anchor")
            self.ids.add(anchor)
        if tag == "a" and (link.get("href") or "").strip() in {"", "#"}:
            self.errors.add("Empty download link. Show unavailable channels as text.")
        if tag == "link":
            # Home Assistant compares the whole rel attribute, not a list of tokens.
            self.links.add((link.get("rel"), link.get("href")))


missing = False
for page in ("index", "documentation", "install", "privacy"):
    path = Path("_site", page + ".html")
    if not path.is_file() or not path.stat().st_size:
        missing = True
        print(f"::error::Missing product page: {path}")
    elif page == "install":
        parser = PageLinks()
        parser.feed(path.read_text(encoding="utf-8"))
        for error in sorted(parser.errors):
            missing = True
            print(f"::error file={path}::{error}")

# The native client reads only the first 10,000 bytes of its public sign-in page.
config = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/Page", "_data/oauth.yml")
if config.is_file() and not missing:
    parser = PageLinks()
    with Path("_site/index.html").open("rb") as page:
        parser.feed(page.read(10_000).decode("utf-8", errors="replace"))
    settings = config.read_text(encoding="utf-8")
    for key, rel in (("oauth_client_id", "canonical"), ("oauth_redirect_uri", "redirect_uri")):
        values = re.findall(rf"^[ \t]*{key}[ \t]*:[ \t]*(.*)$", settings, re.M)
        value = values[0].strip() if len(values) == 1 else ""
        if not value or (rel, value) not in parser.links:
            missing = True
            print(f"::error file={config}::Expected one {key} and a matching {rel} link in the first 10000 bytes of index.html")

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
