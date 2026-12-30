"""Resolve once per maintenance run. Never run code from a consumer checkout."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET


def version(value):
    if not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ValueError(f"Expected a stable version, got {value!r}")
    return tuple(map(int, value.split(".")))


def github(path):
    return json.loads(subprocess.check_output(["gh", "api", "repos/" + path]))


def newest(tags, prefix, series):
    candidates = [tag.removeprefix(prefix) for tag in tags if tag.startswith(prefix)
                  and re.fullmatch(re.escape(series) + r"\.\d+", tag.removeprefix(prefix))]
    return max(candidates, key=version)


def download(url, timeout=15, retries=0):
    return subprocess.check_output(["curl", "--proto", "=https", "-fsSL", "--retry", str(retries),
                                    "--max-time", str(timeout), url])


def digest(url):
    archive = download(url, timeout=180, retries=2)
    if not archive.startswith((b"\x1f\x8b", b"\xfd7zXZ\x00")):
        raise ValueError("Unexpected archive: " + url)
    return hashlib.sha256(archive).hexdigest()


def asset(release, name):
    item, = [a for a in release["assets"] if a["name"] == name]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", item["digest"]):
        raise ValueError("Missing GitHub release digest for " + name)
    return item["digest"].split(":")[1]


def resolve_xcode(fetch=download):
    base = "https://raw.githubusercontent.com/actions/runner-images/main/"
    try:
        feed = ET.fromstring(fetch("https://developer.apple.com/news/releases/rss/"))
        builds = {}
        for title in feed.iterfind("channel/item/title"):
            match = re.fullmatch(r"Xcode ([1-9][0-9]*)(?:\.[0-9]+)* \(([A-Za-z0-9]+)\)", (title.text or "").strip())
            if match:
                builds.setdefault(match[1], set()).add(match[2])
        labels = fetch(base + "README.md").decode() if builds else ""
        for major in sorted(builds, key=int, reverse=True):
            if f"`xcode-{major}`" not in labels:
                continue
            image = fetch(base + f"images/macos/xcode-{major}-arm64-Readme.md")
            for row in image.decode().splitlines():
                fields = row.split("|")
                if len(fields) >= 5 and fields[2].strip() in builds[major] and "/Applications/Xcode" in fields[3]:
                    return {"xcode": {"version": major}}
    except (OSError, subprocess.CalledProcessError, ET.ParseError, LookupError, ValueError) as error:
        print(error, file=sys.stderr)
    print("::warning::No confirmed Xcode runner. Keeping existing labels.", file=sys.stderr)
    return {}


def resolve():
    # Keep ABI-compatible release trains. Never take prereleases or resolve at build time.
    sparkle = github("sparkle-project/Sparkle/releases/latest")
    sp = sparkle["tag_name"]
    if version(sp)[0] != 2 or sparkle["prerelease"]:
        raise ValueError("Review Sparkle major upgrade before changing the updater")
    releases = {r["tag_name"]: r for r in github("openssl/openssl/releases?per_page=100")
                if not r["prerelease"] and not r["draft"]}
    ssl = newest(releases, "openssl-", "3.5")
    ff = newest([t["name"] for t in github("FFmpeg/FFmpeg/tags?per_page=100")], "n", "7.1")
    qt = newest([t["name"] for t in github("qt/qtbase/tags?per_page=100")], "v", "6.12")
    return {
        "sparkle": {"version": sp, "revision": github("sparkle-project/Sparkle/commits/" + sp)["sha"],
                    "binary_sha256": asset(sparkle, f"Sparkle-{sp}.tar.xz"),
                    "sha256": digest(f"https://codeload.github.com/sparkle-project/Sparkle/tar.gz/refs/tags/{sp}")},
        "openssl": {"version": ssl, "sha256": asset(releases["openssl-" + ssl], f"openssl-{ssl}.tar.gz")},
        "ffmpeg": {"version": ff, "xz": digest(f"https://ffmpeg.org/releases/ffmpeg-{ff}.tar.xz")},
        "qt": {"version": qt},
        **resolve_xcode(),
    }


def apply(catalog):
    files = {}

    def read(name):
        path = Path(name)
        if (not re.fullmatch(r"[a-zA-Z0-9._ /-]+", name) or path.is_absolute() or ".." in path.parts
                or not path.parts or path.parts[0] == ".git" or name.startswith("-") or path.resolve() != Path.cwd() / path or not path.is_file()):
            raise ValueError("Missing or linked dependency input: " + name)
        if name not in files:
            files[name] = path.read_text()
        return files[name]

    # A binding is literal text followed by a version or checksum. Never execute
    # consumer code or accept consumer regular expressions in the publisher job.
    def update(name, bindings, state=None):
        candidate = catalog[name]
        old = dict(state or {})
        edits = {}
        for path, fields in bindings.items():
            for field in sorted(fields, key=lambda key: key != "version"):
                value = r"\d+\.\d+\.\d+" if field == "version" else r"[0-9a-f]{64}"
                for prefix in fields[field]:
                    if "{version}" in prefix:
                        prefix = prefix.replace("{version}", old["version"])
                    pattern = re.escape(prefix) + f"({value})" + r"(?!\w|\.\d)" if prefix else f"^({value})$"
                    hits = list(re.finditer(pattern, read(path)))
                    if not hits or any(old.setdefault(field, m[1]) != m[1] for m in hits):
                        raise ValueError(f"Inconsistent {name} {field} in {path}")
                    edits.setdefault(path, []).extend((*m.span(1), candidate[field]) for m in hits)
        if version(candidate["version"]) < version(old["version"]):
            return
        for key in old.keys() - {"version"}:
            size = 40 if key == "revision" else 64
            if not all(re.fullmatch(f"[0-9a-f]{{{size}}}", item[key]) for item in (old, candidate)):
                raise ValueError("Invalid digest for " + name)
            if candidate["version"] == old["version"] and candidate[key] != old[key]:
                raise ValueError("Source changed without a new version: " + name)
        for path, spans in edits.items():
            previous = len(files[path])
            for start, end, value in sorted(spans, reverse=True):
                if end > previous:
                    raise ValueError(f"Overlapping declarations in {path}")
                files[path] = files[path][:start] + value + files[path][end:]
                previous = start
        if state is not None:
            state.update({key: candidate[key] for key in ("version", "revision")})

    config = ".github/app-dependencies.json"
    if Path(config).is_file():
        for name, bindings in json.loads(read(config)).items():
            update(name, bindings)

    setup = ".github/actions/apple-signing/sparkle/action.yml"
    if "sparkle" in catalog and Path(setup).is_file():
        update("sparkle", {setup: {"version": ["  version="], "binary_sha256": ["  sha256="]}})

    if "xcode" in catalog:
        major = catalog["xcode"]["version"]
        if not re.fullmatch(r"[1-9][0-9]*", major):
            raise ValueError("Invalid Xcode runner major")
        for workflow in Path(".github/workflows").glob("*.yml"):
            name = str(workflow)
            source = read(name)
            if ".github/actions/apple-toolchain" not in source:
                continue
            # Only direct runner labels and the first (Arm) entry in the C++ runner default.
            labels = r"""(?m)^(    runs-on: xcode-|        default: '\["xcode-)([0-9]+)(?=$|",)"""
            files[name] = re.sub(labels, lambda m: m[1] + str(max(int(major), int(m[2]))), source)

    if "sparkle" in catalog:
        url = "https://github.com/sparkle-project/Sparkle"
        projects = {"Package.resolved": {"Package.swift": {"version": [f'.package(url: "{url}", exact: "']}}}
        for project in Path(".").glob("*/*.xcodeproj"):
            lock = project / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
            projects[str(lock)] = {
                str(project.parent / "project.yml"): {"version": [f"url: {url}\n    exactVersion: "]},
                str(project / "project.pbxproj"): {"version": [
                    f'repositoryURL = "{url}";\n\t\t\trequirement = {{\n\t\t\t\tkind = exactVersion;\n\t\t\t\tversion = ']}}
        for lock, targets in projects.items():
            manifest = next(iter(targets))
            if not Path(lock).is_file() or not Path(manifest).is_file():
                continue
            if targets[manifest]["version"][0] not in read(manifest):
                continue
            data = json.loads(read(lock))
            pins = [pin["state"] for pin in data["pins"] if pin["identity"] == "sparkle" and pin.get("location", url) == url]
            if not pins:
                continue
            state, = pins
            before = state.copy()
            update("sparkle", targets, state)
            if before != state:
                if manifest == "Package.swift" and data.get("originHash"):
                    data["originHash"] = hashlib.sha256(files[manifest].encode()).hexdigest()
                files[lock] = json.dumps(data, indent=2, separators=(",", " : "), ensure_ascii=False) + "\n"

    for path, data in files.items():
        if Path(path).read_text() != data:
            Path(path).write_text(data)
            print(path)


if __name__ == "__main__":
    if sys.argv[1:] == ["resolve"]:
        print(json.dumps(resolve(), separators=(",", ":")))
    elif sys.argv[1:] == ["apply"]:
        apply(json.load(sys.stdin))
    else:
        sys.exit("Expected resolve or apply")
