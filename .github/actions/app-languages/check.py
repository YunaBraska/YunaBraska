"""Verify the common app language floor in Git, even with a sparse checkout."""
import json
from pathlib import PurePosixPath
import re
import subprocess
import xml.etree.ElementTree as ET
from collections import defaultdict

# Top spoken languages (first and second language combined) plus Swedish.
REQUIRED = set("en zh hi es ar fr bn pt id ur ru de ja pcm mr vi te sw ha tr sv".split())


def read(path):
    return subprocess.check_output(["git", "show", f"HEAD:{path}"])


def entries():
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"])
    for filename in tree.decode(errors="surrogateescape").split("\0"):
        path = PurePosixPath(filename)
        if path.name == "Localizable.strings" and path.parent.suffix == ".lproj":
            pairs = re.findall(r'^\s*"((?:\\.|[^"\\])*)"\s*=\s*"((?:\\.|[^"\\])*)";', read(path).decode(), re.M)
            yield path.parent.stem, {key for key, value in pairs if value.strip()}
        elif path.name == "Localizable.xcstrings":
            catalog = json.loads(read(path))
            for key, entry in catalog["strings"].items():
                if entry.get("shouldTranslate", True) and key:
                    yield catalog["sourceLanguage"], {key}
                    for code, unit in entry.get("localizations", {}).items():
                        text = unit.get("stringUnit", {})
                        if text.get("value", "").strip() or unit.get("variations"):
                            yield code, {key}
        elif path.name == "locales.json":
            catalog = json.loads(read(path))
            if catalog.get("english"):
                yield "en", set(catalog["english"])
            for entry in catalog["languages"]:
                if entry["text"]:
                    yield entry["code"], {k for k, v in entry["text"].items() if v}
        elif match := re.fullmatch(r".+_([a-z]{2,3}(?:[-_]\w+)?)\.ts", path.name):
            messages = ET.fromstring(read(path)).findall("context")
            source, translated = set(), set()
            for context in messages:
                for message in context.findall("message"):
                    value = message.find("translation")
                    if value is not None and value.get("type") in ("obsolete", "vanished"):
                        continue
                    key = (context.findtext("name"), message.findtext("source"), message.findtext("comment"))
                    source.add(key)
                    if value is not None and value.get("type") != "unfinished" and "".join(value.itertext()).strip():
                        translated.add(key)
            yield "en", source
            yield match[1], translated


available = defaultdict(set)
for locale, keys in entries():
    available[re.split("[-_]", locale)[0]].update(keys)
if not available:
    raise SystemExit("No UI catalog found in the app checkout.")
missing = REQUIRED - available.keys()
if missing:
    raise SystemExit("Missing UI languages: " + ", ".join(sorted(missing)))
gaps = [f"{code}: {len(available['en'] - available[code])}" for code in sorted(REQUIRED)
        if available['en'] - available[code]]
if gaps:
    print("::warning::Missing or empty UI translations compared with English: " + ", ".join(gaps))
print(f"All {len(REQUIRED)} required UI languages have catalogs.")
