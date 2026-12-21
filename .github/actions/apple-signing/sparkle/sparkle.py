"""Prepare a direct macOS bundle before signing, then sign the exact distribution ZIP."""
import argparse
import base64
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

RELEASES = "https://github.com/" + os.environ["GITHUB_REPOSITORY"] + "/releases"


def embed(app, sdk, feed, public):
    contents = app / "Contents"
    if (contents / "embedded.provisionprofile").exists():
        raise SystemExit("Cannot embed updates in a provisioned package")
    plist = contents / "Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update(SUFeedURL=feed, SUPublicEDKey=public, SURequireSignedFeed=True,
                SURequireFeedBundleIdentifier=True, SUVerifyUpdateBeforeExtraction=True,
                SUAllowsAutomaticUpdates=False, SUScheduledCheckInterval=7 * 24 * 60 * 60)
    plist.write_bytes(plistlib.dumps(info))
    shutil.copyfile(sdk / "LICENSE", contents / "Resources/Sparkle-LICENSE.txt")
    framework = contents / "Frameworks/Sparkle.framework"
    if framework.parent.is_symlink():
        raise SystemExit("Invalid framework directory")
    shutil.copytree(sdk / framework.name, framework, symlinks=True)
    identity = os.environ["MACOS_SIGNING_IDENTITY"]
    sign = ["codesign", "--force", "--options", "runtime", "--sign", identity]
    if identity != "-":
        sign += ["--timestamp", "--keychain", os.environ["MACOS_SIGNING_KEYCHAIN"]]
    helpers = framework / "Versions/Current"
    for helper in ("Autoupdate", "Updater.app", "XPCServices/Installer.xpc", "XPCServices/Downloader.xpc"):
        preserve = ["--preserve-metadata=entitlements"] if helper.endswith("Downloader.xpc") else []
        subprocess.run([*sign, *preserve, helpers / helper], check=True)
    subprocess.run([*sign, framework], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", framework], check=True)


def sign_feed(archive, sdk, feed, public):
    key = os.environ.pop("UPDATE_PRIVATE_KEY").strip().encode()
    if len(base64.b64decode(key, validate=True)) != 32:
        raise SystemExit("Invalid update signing key")
    with zipfile.ZipFile(archive) as package:
        plist, = [name for name in package.namelist() if name.endswith(".app/Contents/Info.plist") and name.count("/") == 2]
        info = plistlib.loads(package.read(plist))
    if (info.get("SUFeedURL") != feed or info.get("SUPublicEDKey") != public
            or not info.get("SURequireSignedFeed") or not info.get("SUVerifyUpdateBeforeExtraction")):
        raise SystemExit("Archive does not match the update channel")
    version = info["CFBundleVersion"]
    if version != info["CFBundleShortVersionString"] or version != os.environ["VERSION"]:
        raise SystemExit("Unexpected update version")
    prefix = f"{RELEASES}/download/{version}/"
    output = archive.with_name(feed.rsplit("/", 1)[1])
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        os.link(archive, Path(tmp) / archive.name)
        candidate = Path(tmp) / output.name
        subprocess.run([sdk / "bin/generate_appcast", "--ed-key-file", "-", "--maximum-deltas", "0",
                        "--download-url-prefix", prefix, "-o", candidate, tmp], input=key, check=True)
        channel = ET.parse(candidate).find("./channel")
        item, = channel.findall("item")
        if (channel.findtext("{*}bundleIdentifier") != info["CFBundleIdentifier"]
                or item.findtext("{*}version") != version):
            raise SystemExit("Unexpected update identity")
        enclosure = item.find("enclosure")
        if enclosure.get("url") != prefix + archive.name or int(enclosure.get("length")) != archive.stat().st_size:
            raise SystemExit("Unexpected update archive URL or size")
        verify = [sdk / "bin/sign_update", "--ed-key-file", "-", "--verify"]
        signature = enclosure.attrib["{http://www.andymatuschak.org/xml-namespaces/sparkle}edSignature"]
        subprocess.run([*verify, archive, signature], input=key, check=True)
        subprocess.run([*verify, candidate], input=key, check=True)
        candidate.replace(output)


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("command", choices=["embed", "feed"])
parser.add_argument("path", type=Path)
parser.add_argument("--arch", choices=["arm64", "x64", "universal"], default="universal")
args = parser.parse_args()
url = f"{RELEASES}/latest/download/appcast-macos-{args.arch}.xml"
public_key = os.environ["UPDATE_PUBLIC_KEY"]
if len(base64.b64decode(public_key, validate=True)) != 32:
    raise SystemExit("Invalid Sparkle public key")
operation = embed if args.command == "embed" else sign_feed
operation(args.path.resolve(), Path(os.environ["SPARKLE_ROOT"]), url, public_key)
