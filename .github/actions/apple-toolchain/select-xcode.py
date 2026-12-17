"""Choose an installed Xcode using Apple's release build numbers, including renamed RCs."""

from pathlib import Path
import plistlib
import re
import sys
import xml.etree.ElementTree as ET


def version(value):
    return tuple(map(int, value.split(".")))


def releases(feed):
    # A stable release can have the same build number as its release candidate.
    stable = {}
    previews = set()
    try:
        channel = ET.fromstring(feed).find("channel")
    except (ET.ParseError, LookupError, ValueError):
        return stable, previews
    if channel is not None:
        for title in channel.iterfind("item/title"):
            match = re.fullmatch(r"Xcode (\d+(?:\.\d+)*)(.*?) \(([A-Za-z0-9]+)\)", (title.text or "").strip())
            if match:
                number, qualifier, build = match.groups()
                if qualifier:
                    previews.add(build)
                else:
                    stable[build] = number
    return stable, previews


def select(candidates, feed):
    stable, previews = releases(feed)
    latest = max(stable, key=lambda build: version(stable[build]), default=None)
    installed = {}
    for path in candidates:
        try:
            developer = Path(path).resolve(strict=True)
            if "\n" in str(developer) or "\r" in str(developer) or not (developer / "usr/bin/xcodebuild").is_file():
                continue
            info = plistlib.loads((developer.parent / "version.plist").read_bytes())
            number = info["CFBundleShortVersionString"]
            build = info["ProductBuildVersion"]
            if not re.fullmatch(r"\d+(?:\.\d+)*", number) or not re.fullmatch(r"[a-zA-Z0-9]+", build):
                continue
        except (OSError, RuntimeError, KeyError, TypeError, plistlib.InvalidFileException):
            continue
        name = developer.parent.parent.name.lower().replace("_", " ").replace("-", " ")
        if build not in stable and (build in previews or any(word in name for word in ("beta", "rc", "release candidate"))):
            continue
        installed.setdefault(build, (number, developer))
    if not installed:
        sys.exit("Install a stable Xcode before starting this build.")
    selected = latest if latest in installed else max(installed, key=lambda build: version(installed[build][0]))
    number, developer = installed[selected]
    if latest and selected != latest:
        print(f"::warning::Xcode {stable[latest]} ({latest}) is missing on this runner. Using {number} ({selected}).",
              file=sys.stderr)
    elif not latest:
        print(f"Could not check Apple releases. Using installed Xcode {number} ({selected}).", file=sys.stderr)
    return developer


if __name__ == "__main__":
    print(select(sys.argv[1:], sys.stdin.buffer.read()))
