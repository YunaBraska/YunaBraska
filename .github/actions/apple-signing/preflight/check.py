"""Test signing on a temporary copy. Never export a release artifact."""

import base64
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import tempfile


# Unpacked executables from the official apple-codesign/0.29.0 macOS archives.
DIGESTS = {
    "6c4623db45f1d89af439a2ce42fd65798ef56aaaa3e4ced48879be05f750aacb",  # arm64
    "21588902f0698182c21b14d9623c424eb32595f675ace5b31dc1c3f3b0223ec1",  # x86_64
}


def check():
    source = Path(os.environ["APP"]).absolute()
    if not source.is_dir() or source.is_symlink() or source.suffix != ".app":
        raise SystemExit("Expected a built .app directory.")
    source = source.resolve()

    if not os.environ.get("CERTIFICATE") or not os.environ.get("CERTIFICATE_PASSWORD"):
        raise SystemExit("A signing certificate and password are required.")

    temp = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()).resolve(strict=True)
    if temp.is_relative_to(source):
        raise SystemExit("The temporary directory must be outside the app.")
    with tempfile.TemporaryDirectory(prefix="apple-signing-check.", dir=temp) as folder:
        work = Path(folder)
        app = work / source.name
        shutil.copytree(source, app, symlinks=True)
        for path in app.rglob("*"):
            if path.is_symlink() and not path.resolve(strict=True).is_relative_to(app):
                raise SystemExit("Refusing to sign a link outside the app copy.")

        mac = (app / "Contents/Info.plist").is_file()
        profile = Path("Contents/embedded.provisionprofile" if mac else "embedded.mobileprovision")
        installer = os.environ.get("INSTALLER_CERTIFICATE")
        entitlements = os.environ.get("ENTITLEMENTS")
        permissions = Path(entitlements).read_bytes() if entitlements else None
        expected = plistlib.loads(permissions) if permissions is not None else {}
        app_id = "com.apple.application-identifier" if mac else "application-identifier"
        store = bool(installer) or not mac or (app / profile).exists() or app_id in expected
        if store:
            if not (app / profile).is_file() or not entitlements:
                raise SystemExit("Store checks require an embedded profile and app entitlements.")
            bundle = plistlib.loads((app / profile.parent / "Info.plist").read_bytes())["CFBundleIdentifier"]
            if not bundle or expected.get(app_id, "").partition(".")[2] != bundle:
                raise SystemExit("The App ID must match the complete bundle identifier.")
        if installer and not mac:
            raise SystemExit("Installer signing requires a macOS app.")

        signer = work / "rcodesign"
        shutil.copyfile(os.environ["RCODESIGN"], signer)
        if hashlib.sha256(signer.read_bytes()).hexdigest() not in DIGESTS:
            raise SystemExit("Unexpected rcodesign binary. Use the official macOS 0.29.0 release.")
        signer.chmod(0o500)
        env = dict(PATH="/usr/bin:/bin:/usr/sbin:/sbin", HOME=folder, CFFIXED_USER_HOME=folder, TMPDIR=folder)

        def run(*command):
            result = subprocess.run(command, env=env, cwd=work, capture_output=True, timeout=180)
            if result.returncode:
                operation = f"codesign {command[1]}" if command[0] == "codesign" else Path(command[0]).name
                raise SystemExit(f"{operation} failed for {Path(command[-1]).suffix}.")
            return result.stdout

        def sign(path, certificate, *flags):
            with tempfile.TemporaryDirectory(dir=work) as private:
                archive = Path(private) / "key.p12"
                password = Path(private) / "password"
                archive.write_bytes(base64.b64decode("".join(certificate.split()), validate=True))
                password.write_bytes(os.environ["CERTIFICATE_PASSWORD"].encode())
                run(signer, "-C", "/dev/null", "sign", "--timestamp-url", "none",
                    "--p12-file", archive, "--p12-password-file", password, *flags, path)

        flags = ["--code-signature-flags", "runtime"] if mac else []
        if permissions is not None:
            plist = work / "entitlements.plist"
            plist.write_bytes(permissions)
            flags.extend(["--entitlements-xml-file", plist])
        sign(app, os.environ["CERTIFICATE"], *flags)
        run("codesign", "--verify", "--deep", "--strict", app)
        run("codesign", "--display", "--extract-certificates=signer", app)
        if not (work / "signer0").is_file():
            raise SystemExit("Missing signing certificate.")
        if permissions is not None:
            actual = plistlib.loads(run("codesign", "--display", "--xml", "--entitlements", "-", app))
            if actual != expected:
                raise SystemExit("Signed entitlements differ from the requested values.")
        if store:
            roots = work / "apple.pem"
            roots.write_bytes(run("security", "find-certificate", "-a", "-p", "-c", "Apple Root CA",
                                  "/System/Library/Keychains/SystemRootCertificates.keychain"))
            metadata = plistlib.loads(run("openssl", "smime", "-verify", "-inform", "DER", "-purpose", "any",
                                          "-CAfile", roots, "-in", app / profile))
            if metadata["ExpirationDate"] <= datetime.now(timezone.utc).replace(tzinfo=None):
                raise SystemExit("The provisioning profile has expired.")
            if (work / "signer0").read_bytes() not in metadata["DeveloperCertificates"]:
                raise SystemExit("The signing certificate is not in the provisioning profile.")
            if (actual[app_id] != metadata["Entitlements"][app_id]
                    or actual.get("com.apple.developer.team-identifier") not in metadata["TeamIdentifier"]):
                raise SystemExit("The signed app and provisioning profile must match the same app and team.")
        print("App signature verified.")
        if installer:
            package = work / "test.pkg"
            run("productbuild", "--component", app, "/Applications", package)
            sign(package, installer)
            run("pkgutil", "--check-signature", package)
            print("Installer signature verified.")


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        check()
    except (OSError, ValueError, KeyError, RuntimeError, plistlib.InvalidFileException, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"Signing check failed ({type(error).__name__}).") from None
