#!/usr/bin/env python3
"""Verify an unchanged signed Sparkle payload and an existing profile in CI."""

import argparse
from contextlib import contextmanager
import functools
import hashlib
import http.server
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile
import threading
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET


FEED = "appcast.xml"
LOCAL_FEED = "http://127.0.0.1:8765"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(*arguments):
    result = subprocess.run(list(map(str, arguments)), text=True, capture_output=True, timeout=160)
    if result.returncode:
        raise RuntimeError(f"{arguments[0]} exited {result.returncode}\n{result.stdout}{result.stderr}")
    return result.stdout + result.stderr


def asset_name(feed, loopback=False):
    enclosures = ET.parse(feed).findall("./channel/item/enclosure")
    require(len(enclosures) == 1, f"Expected exactly one Sparkle payload in {feed}")
    url = enclosures[0].attrib["url"]
    asset = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*\.(dmg|zip)", asset), "Invalid Sparkle asset name")
    if loopback:
        require(url == f"{LOCAL_FEED}/{asset}", "Candidate feed must point to the signed local asset")
    return asset


def extract(archive, directory):
    directory.mkdir()
    if archive.suffix == ".zip":
        run("ditto", "-x", "-k", archive, directory)
    else:
        with tempfile.TemporaryDirectory(prefix="sparkle-dmg-") as mount:
            run("hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, archive)
            try:
                apps = list(Path(mount).glob("*.app"))
                require(len(apps) == 1, f"Expected one application in {archive.name}")
                run("ditto", apps[0], directory / apps[0].name)
            finally:
                run("hdiutil", "detach", mount)
    apps = list(directory.glob("*.app"))
    require(len(apps) == 1, f"Expected one installed application from {archive.name}")
    return apps[0]


def signed_identity(app):
    metadata = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    run("codesign", "--verify", "--deep", "--strict", app)
    run("xcrun", "stapler", "validate", app)
    details = dict(line.split("=", 1) for line in run("codesign", "-dv", "--verbose=4", app).splitlines()
                   if "=" in line)
    require(details.get("TeamIdentifier") not in (None, "not set"), f"Developer ID missing: {app.name}")
    return metadata, details


def check_update_keys(current, candidate, staged, same_certificate):
    require(current and candidate == (staged or current), "Unexpected Sparkle key")
    if staged:
        require(current != staged and same_certificate,
                "A Sparkle rotation requires a different key and the same Developer ID certificate")


def prepare_candidate(directory):
    # This is the disposable runner's copy, never the artifact sent to the publisher.
    feed = directory / FEED
    if not feed.exists():
        (directory / "appcast-v2.xml").rename(feed)
    local = directory / "upgrade-test" / FEED
    if local.exists():
        require(asset_name(local, loopback=True) == asset_name(feed), "Upgrade test targets a different payload")
        feed.write_bytes(local.read_bytes())
    return directory / asset_name(feed, loopback=True)


def check_bridge(directory, old_url, new_url):
    require(old_url.endswith("/appcast.xml") and new_url == old_url.removesuffix(FEED) + "appcast-v2.xml",
            "The bridge must move the app to its new signed feed")
    previous = asset_name(directory / FEED, loopback=True)
    release = (directory / "upgrade-test" / FEED).is_file()
    require(previous.endswith(".dmg") and previous == asset_name(directory / "appcast-v2.xml", loopback=not release),
            "Both signed feeds must deliver the same disk image")


def check_profile(profile, identifier, *, seed):
    fixture = json.loads(profile.read_text())
    values = fixture["values"]
    require(isinstance(values, dict) and values, "The fixture must exercise real product preferences")
    if "file" in fixture:
        root = Path.home() / "Library"
        data_file = (root / fixture["file"]).resolve()
        require(data_file.is_relative_to(root.resolve()), "The test profile must stay in the runner's Library")
        if seed:
            require(not data_file.exists(), "Expected a fresh runner without an existing profile")
            data_file.parent.mkdir(parents=True, exist_ok=True)
            data_file.write_text(json.dumps(values))
        observed = json.loads(data_file.read_text())
    else:
        if seed:
            for key, value in values.items():
                flags = {bool: "-bool", int: "-int", str: "-string"}
                require(type(value) in flags, f"Unsupported defaults fixture value: {key}")
                run("defaults", "write", identifier, key, flags[type(value)],
                    str(value).lower() if isinstance(value, bool) else str(value))
        observed = plistlib.loads(run("defaults", "export", identifier, "-").encode())
    for key, expected in values.items():
        require(type(observed.get(key)) is type(expected) and observed[key] == expected,
                f"The installed app lost or changed preference {key!r}")


@contextmanager
def serve_candidate(candidate):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=candidate)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 8765), handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()


def upgrade(baseline, candidate, profile, report):
    require(os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
            "The upgrade test requires a disposable GitHub runner")
    report.mkdir(parents=True, exist_ok=True)
    candidate_asset = prepare_candidate(candidate)
    with tempfile.TemporaryDirectory(prefix="sparkle-upgrade-") as temporary:
        root = Path(temporary)
        installed = extract(baseline / asset_name(baseline / FEED), root / "installed")
        expected = extract(candidate_asset, root / "expected")
        old, old_signature = signed_identity(installed)
        new, new_signature = signed_identity(expected)
        identifier = old["CFBundleIdentifier"]
        require(identifier == new["CFBundleIdentifier"], "The update changes bundle identity")
        require(old_signature["TeamIdentifier"] == new_signature["TeamIdentifier"], "The Developer ID team changed")
        staged = os.environ.get("MACOS_UPDATE_NEXT_PUBLIC_KEY", "")
        if not staged:
            require(old["SUFeedURL"] == new["SUFeedURL"], "Unexpected change to the signed update URL")
        same_certificate = False
        if staged:
            check_bridge(candidate, old["SUFeedURL"], new["SUFeedURL"])
            for setting in ("SURequireSignedFeed", "SUVerifyUpdateBeforeExtraction"):
                require(not old.get(setting) or new.get(setting) is True, f"Rotation disabled {setting}")
            for app, prefix in ((installed, "old"), (expected, "new")):
                run("codesign", "--display", f"--extract-certificates={root / prefix}", app)
            same_certificate = (root / "old0").read_bytes() == (root / "new0").read_bytes()
        check_update_keys(old["SUPublicEDKey"], new["SUPublicEDKey"], staged, same_certificate)
        version = new["CFBundleVersion"]
        require(tuple(map(int, version.split("."))) > tuple(map(int, old["CFBundleVersion"].split("."))),
                "The candidate must be newer than the last stable package")
        check_profile(profile, identifier, seed=True)
        run("defaults", "write", identifier, "SUFeedURL", f"{LOCAL_FEED}/{FEED}")
        try:
            with serve_candidate(candidate):
                result = subprocess.run(["xcrun", "swift", str(Path(__file__).with_suffix(".swift")),
                                         str(installed), identifier, version],
                                        text=True, capture_output=True, timeout=210)
                (report / "sparkle.log").write_text(result.stdout + result.stderr)
                require(result.returncode == 0, f"Sparkle could not upgrade:\n{result.stdout}{result.stderr}")
        finally:
            run("defaults", "delete", identifier, "SUFeedURL")
        actual, actual_signature = signed_identity(installed)
        require(actual["CFBundleVersion"] == version and actual_signature["CDHash"] == new_signature["CDHash"],
                "The installed app is not the unchanged signed candidate")
        check_profile(profile, identifier, seed=False)
        with candidate_asset.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        proof = {"from": old["CFBundleShortVersionString"], "to": new["CFBundleShortVersionString"],
                 "from_build": old["CFBundleVersion"], "to_build": version, "payload_sha256": digest,
                 "sparkle_install": "passed", "relaunch": "passed", "saved_preferences": "passed"}
        if staged:
            proof["key_rotation"] = "passed"
            proof["same_developer_certificate"] = same_certificate
        (report / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
        print(json.dumps(proof))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--read-feed", type=Path)
    for argument in ("baseline", "candidate", "profile", "report"):
        parser.add_argument(f"--{argument}", type=Path)
    args = parser.parse_args()
    if args.read_feed:
        print(asset_name(args.read_feed))
    else:
        require(all((args.baseline, args.candidate, args.profile, args.report)), "Missing upgrade-test paths")
        upgrade(args.baseline.resolve(), args.candidate.resolve(), args.profile.resolve(), args.report.resolve())


if __name__ == "__main__":
    main()
