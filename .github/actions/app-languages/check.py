"""Verify the common app language floor in Git, even with a sparse checkout."""
import json
from pathlib import PurePosixPath
import re
import subprocess

# Top spoken languages (first and second language combined) plus Swedish.
REQUIRED = set("en zh hi es ar fr bn pt id ur ru de ja pcm mr vi te sw ha tr sv".split())


def read(path):
    return subprocess.check_output(["git", "show", f"HEAD:{path}"])


def languages():
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"])
    for filename in tree.decode(errors="surrogateescape").split("\0"):
        path = PurePosixPath(filename)
        if path.name == "Localizable.strings" and path.parent.suffix == ".lproj":
            yield path.parent.stem
        elif path.name == "Localizable.xcstrings":
            catalog = json.loads(read(path))
            yield catalog["sourceLanguage"]
            for entry in catalog["strings"].values():
                yield from entry.get("localizations", {})
        elif path.name == "locales.json":
            for entry in json.loads(read(path))["languages"]:
                if entry["text"]:
                    yield entry["code"]
        elif match := re.fullmatch(r".+_([a-z]{2,3}(?:[-_]\w+)?)\.ts", path.name):
            # Qt apps use English source text and one catalog per translated language.
            yield "en"
            yield match[1]


available = {re.split("[-_]", code)[0] for code in languages()}
if not available:
    raise SystemExit("No UI catalog found in the app checkout.")
missing = REQUIRED - available
if missing:
    raise SystemExit("Missing UI languages: " + ", ".join(sorted(missing)))
print(f"All {len(REQUIRED)} required UI languages have catalogs.")
