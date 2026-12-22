"""Check known Store policy violations in the packaged app."""

import argparse
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile


MARKERS = {
    "donation or external checkout": (
        "github.com/sponsors", "buymeacoffee.com", "ko-fi.com", "liberapay.com",
        "patreon.com/", "paypal.com/donate", "paypal.me/", "buy.stripe.com/", "checkout.stripe.com/",
    ),
    "in-app purchase": ("SKPaymentQueue", "SKProductsRequest", "$s8StoreKit7ProductV8purchase"),
    "direct updater": ("Sparkle.framework", "SUFeedURL", "SUPublicEDKey"),
}
ENCODED_MARKERS = {
    reason: tuple(marker.lower().encode(encoding)
                  for marker in markers for encoding in ("ascii", "utf-16-le", "utf-16-be"))
    for reason, markers in MARKERS.items()
}
# These iOS imports distinguish video capture from AVFoundation's audio APIs.
CAMERA_PURPOSE = "NSCameraUsageDescription"
CAMERA_IMPORTS = (b"_objc_class_$_avcapturevideodataoutput", b"_objc_class_$_avcapturephotooutput")
MACHO_MAGIC = {bytes.fromhex(value) for value in ("cffaedfe", "cefaedfe", "feedfacf", "feedface", "cafebabe", "cafebabf")}
OVERLAP = max(len(marker) for markers in (*ENCODED_MARKERS.values(), CAMERA_IMPORTS) for marker in markers) - 1
SIGNING_FILES = {"embedded.mobileprovision", "embedded.provisionprofile"}
SIGNING_DIRECTORIES = {"_CodeSignature", "_MASReceipt"}
# Target App Store Connect diagnostics, not the complete BCP 47 registry.
UNSUPPORTED_IOS_LOCALE = re.compile(r"cnr$|^[a-z]{2,8}(?:-[a-z]{4})?-[0-9]{3}(?:-|$)", re.IGNORECASE)


def check_app(app, artifact_type):
    mac = artifact_type == ".pkg" or (artifact_type == ".app" and (app / "Contents").is_dir())
    path = (app / "Contents" if mac else app) / "Info.plist"
    if app.is_symlink() or path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing app bundle metadata: {app}")
    info = plistlib.loads(path.read_bytes())
    if not isinstance(info, dict):
        raise ValueError("Expected bundle metadata dictionary")
    ios = artifact_type == ".ipa" or (not mac and info.get("DTPlatformName") == "iphoneos")
    expected = {"CFBundleIdentifier": os.getenv("STORE_EXPECTED_BUNDLE"),
                "CFBundleShortVersionString": os.getenv("STORE_EXPECTED_VERSION"),
                "CFBundleVersion": os.getenv("STORE_EXPECTED_BUILD")}
    if any(value is not None for value in expected.values()):
        for key, value in expected.items():
            if not value or info.get(key) != value:
                raise ValueError(f"{key} does not match the planned Store upload")
    profile = app / "Contents/embedded.provisionprofile"
    if not ios and not profile.is_symlink() and profile.is_file() and (profile.stat().st_mode & 0o444) != 0o444:
        yield profile.relative_to(app), "macOS provisioning profile is not readable by all users (90255)"

    def fail(error):
        raise error

    for directory, children, names in os.walk(app, onerror=fail):
        children[:] = sorted(set(children) - SIGNING_DIRECTORIES)
        for name in children + sorted(set(names) - SIGNING_FILES):
            path = Path(directory) / name
            relative = path.relative_to(app)
            if ios and path.suffix == ".lproj" and path.is_dir():
                if UNSUPPORTED_IOS_LOCALE.match(path.stem):
                    yield relative, "unsupported iOS localization directory"
                if any(part.endswith(".lproj") for part in relative.parts[:-1]):
                    yield relative, "nested iOS localization directory"
            if ios and name == "Info.plist" and path.parent.suffix in {".app", ".appex"}:
                plist = plistlib.loads(path.read_bytes())
                if not isinstance(plist, dict):
                    raise ValueError(f"Expected bundle metadata dictionary: {relative}")
                locales = plist.get("CFBundleLocalizations", [])
                if not isinstance(locales, list) or not all(isinstance(locale, str) for locale in locales):
                    raise ValueError(f"Expected CFBundleLocalizations array of strings: {relative}")
                for locale in locales:
                    if UNSUPPORTED_IOS_LOCALE.match(locale):
                        yield relative, f"unsupported CFBundleLocalizations: {locale}"
            if name.lower() == "sparkle.framework":
                yield relative, "direct updater"
            elif path.suffix.lower() == ".storekit":
                yield relative, "in-app purchase configuration"
            elif not path.is_symlink() and path.is_file():
                pending = dict(ENCODED_MARKERS)
                tail = b""
                with path.open("rb") as content:
                    while pending and (chunk := content.read(1024 * 1024)):
                        if not tail and ios and chunk[:4] in MACHO_MAGIC:
                            pending[CAMERA_PURPOSE] = CAMERA_IMPORTS
                        data = tail + chunk.lower()
                        for reason in tuple(pending):
                            if any(marker in data for marker in pending[reason]):
                                if reason == CAMERA_PURPOSE:
                                    bundle = next(parent for parent in path.parents if parent.suffix in {".app", ".appex"})
                                    info = bundle / "Info.plist"
                                    plist = plistlib.loads(info.read_bytes()) if info.is_file() else {}
                                    purpose = plist.get(CAMERA_PURPOSE) if isinstance(plist, dict) else None
                                    if not isinstance(purpose, str) or not purpose.strip():
                                        yield relative, f"camera import needs a non-empty {CAMERA_PURPOSE} ({info.relative_to(app)})"
                                else:
                                    yield relative, reason
                                del pending[reason]
                        tail = data[-OVERLAP:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path, help="An Apple Store .pkg, .ipa or unpacked .app")
    args = parser.parse_args()
    failed = False
    try:
        with tempfile.TemporaryDirectory(prefix="apple-store-policy-") as temporary:
            staging = Path(temporary) / "package"
            artifact = args.artifact
            if artifact.suffix == ".app":
                apps = [artifact]
            elif artifact.suffix == ".ipa":
                with ZipFile(artifact) as archive:
                    archive.extractall(staging)
                apps = list(staging.glob("Payload/*.app"))
            elif artifact.suffix == ".pkg":
                subprocess.run(["/usr/sbin/pkgutil", "--expand-full", str(artifact), str(staging)], check=True)
                apps = list(staging.glob("*.pkg/Payload/*.app"))
            else:
                raise ValueError(f"Unsupported Store artifact extension: {artifact.suffix}")
            if len(apps) != 1:
                raise ValueError(f"Expected one top-level app, found {len(apps)}")
            for path, reason in check_app(apps[0], artifact.suffix):
                print(f"Store policy violation: {reason} in {path}", file=sys.stderr)
                failed = True
    except (OSError, ValueError, BadZipFile, subprocess.CalledProcessError) as error:
        print(f"Cannot check Store artifact: {error}", file=sys.stderr)
        return 2
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
