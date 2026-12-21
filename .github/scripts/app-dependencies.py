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
        "ffmpeg": {"version": ff, "sha256": digest(f"https://github.com/FFmpeg/FFmpeg/archive/refs/tags/n{ff}.tar.gz"),
                   "xz": digest(f"https://ffmpeg.org/releases/ffmpeg-{ff}.tar.xz")},
        "qt": {"version": qt},
        **resolve_xcode(),
    }


def apply(repo, catalog):
    files = {}

    def read(name):
        path = Path(name)
        if path.resolve() != Path.cwd() / path or not path.is_file():
            raise ValueError("Missing or linked dependency input: " + name)
        if name not in files:
            files[name] = path.read_text()
        return files[name]

    def upgrade(name, old, targets, **hashes):
        candidate = catalog[name]
        new = candidate["version"]
        if version(new) < version(old):
            return
        changes = {old: new}
        for key, previous in hashes.items():
            current = candidate[key]
            size = 40 if key == "revision" else 64
            if not all(re.fullmatch(f"[0-9a-f]{{{size}}}", h) for h in (previous, current)):
                raise ValueError("Invalid digest for " + name)
            if new == old and previous != current:
                raise ValueError("Source changed without a new version: " + name)
            changes[previous] = current
        for path in targets:
            data = read(path)
            if old not in data:
                raise ValueError(f"{path} does not match the {name} pin {old}")
            for before, after in changes.items():
                data = re.sub(r"(?<!\d)" + re.escape(before) + r"(?!\d)", after, data)
            files[path] = data

    if repo == "YunaBraska/YunaBraska" and "sparkle" in catalog:
        setup = ".github/actions/apple-signing/sparkle/action.yml"
        (old, checksum), = re.findall(r"(?m)^ +version=([\d.]+)\n +sha256=([0-9a-f]+)$", read(setup))
        upgrade("sparkle", old, [setup], binary_sha256=checksum)

    if repo == "YunaBraska/YunaBraska" and "xcode" in catalog:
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

    if repo in ("YunaBraska/pearch_ha", "YunaBraska/Sentrio", "YunaBraska/issuelight"):
        xcode = repo == "YunaBraska/issuelight"
        project = "IssueLight/IssueLight.xcodeproj/"
        lock = project + "project.xcworkspace/xcshareddata/swiftpm/Package.resolved" if xcode else "Package.resolved"
        manifests = ["IssueLight/project.yml", project + "project.pbxproj", "docs/DEPENDENCIES.md"] if xcode else ["Package.swift"]
        data = json.loads(read(lock))
        state, = [pin["state"] for pin in data["pins"] if pin["identity"] == "sparkle"]
        upgrade("sparkle", state["version"], [lock, *manifests], revision=state["revision"])
        if not xcode and "originHash" in data and files[lock] != Path(lock).read_text():
            origin = hashlib.sha256(files["Package.swift"].encode()).hexdigest()
            files[lock] = files[lock].replace(data["originHash"], origin)

    if repo == "YunaBraska/SquadSpeak":
        manifest = "cmake/source_archives.json"
        archives = json.loads(read(manifest))["archives"]
        native = [manifest, "cmake/build-mobile-dependencies.sh", "tests/macos-ci.sh",
                  "tests/windows-ci.ps1", "docs/third-party/README.txt"]
        for name, prefix, suffix, targets in [
                ("openssl", "openssl-", ".tar.gz", native),
                ("ffmpeg", "FFmpeg-n", ".tar.gz", [*native, "cmake/Dependencies.cmake", "docs/development.md",
                                                  "docs/third-party/QT-FFMPEG-ATTRIBUTION.txt"]),
                ("sparkle", "Sparkle-", "-source.tar.gz", [manifest, "cmake/Updates.cmake",
                                                          "docs/development.md", "docs/third-party/README.txt"])]:
            entry, = [a for a in archives if a["name"].startswith(prefix)]
            old = entry["name"].removeprefix(prefix).removesuffix(suffix)
            upgrade(name, old, targets, **{k: entry[k] for k in ("sha256", "binary_sha256") if k in entry})

    if repo == "YunaBraska/podlord":
        shared = ["scripts/build-native-ios-toolchain.sh", "scripts/install-native-ios-privacy.cmake",
                  "scripts/test-native-ios-privacy.cjs", "scripts/test-native-ios-toolchain.cjs",
                  ".github/workflows/native-ios.yml"]
        mac = "scripts/install-native-macos-toolchain.sh"
        ssl, checksum = re.findall(r"(?m)^SSL_VERSION=([\d.]+)\nSSL_SHA=([0-9a-f]+)$", read(mac))[0]
        upgrade("openssl", ssl, [*shared, mac, "scripts/build-native-android-openssl.sh",
                                 "scripts/test-native-macos-toolchain.cjs"], sha256=checksum)
        checksum, ff = re.findall(r"fetch ffmpeg ([0-9a-f]+) \\\n +https://ffmpeg.org/releases/ffmpeg-([\d.]+)\.tar\.xz", read(shared[0]))[0]
        upgrade("ffmpeg", ff, [*shared, "scripts/build-native-linux-toolchain.sh",
                                "native/tests/linux-package.Dockerfile"], xz=checksum)

    if repo == "YunaBraska/Viamiora":
        upgrade("qt", read("tools/qt-version").strip(), ["tools/qt-version"])

    for path, data in files.items():
        if Path(path).read_text() != data:
            Path(path).write_text(data)
            print(path)


if __name__ == "__main__":
    if sys.argv[1:] == ["resolve"]:
        print(json.dumps(resolve(), separators=(",", ":")))
    elif len(sys.argv) == 3 and sys.argv[1] == "apply":
        apply(sys.argv[2], json.load(sys.stdin))
    else:
        sys.exit("Expected resolve or apply OWNER/REPO")
