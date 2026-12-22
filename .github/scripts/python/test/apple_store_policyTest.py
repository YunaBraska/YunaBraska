from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[4]
CHECK = ROOT / ".github/actions/check-apple-store/app-policy.py"
CAMERA_BINARY = b"\xcf\xfa\xed\xfe_OBJC_CLASS_$_AVCaptureVideoDataOutput"


class AppleStorePolicyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.app = self.directory / "Fixture.app"
        self.app.mkdir()

    def write(self, path, value):
        item = self.app / path
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(value)

    def check(self, artifact=None, **expected):
        return subprocess.run([sys.executable, str(CHECK), str(artifact or self.app)],
                              capture_output=True, text=True, env=expected or None)

    def test_accepts_store_app_with_source_privacy_and_rating_links(self):
        self.write("Info.plist", plistlib.dumps({"CFBundleExecutable": "Fixture"}))
        self.write("Fixture", b"https://github.com/owner/project https://example.org/privacy SKStoreReviewController")
        self.write("_CodeSignature/CodeResources", b"https://github.com/sponsors/owner")
        self.write("embedded.mobileprovision", b"https://github.com/sponsors/owner")
        self.write("_MASReceipt/receipt", b"SKPaymentQueue")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_mac_profile_must_be_readable_without_scanning_its_contents(self):
        self.write("Contents/Info.plist", plistlib.dumps({}))
        self.write("Contents/embedded.provisionprofile", b"SKPaymentQueue")
        profile = self.app / "Contents/embedded.provisionprofile"
        profile.chmod(0o600)
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Contents/embedded.provisionprofile", result.stderr)
        profile.chmod(0o644)
        self.assertEqual(self.check().returncode, 0)

    def test_rejects_mac_updater_frameworks_and_feed_configuration(self):
        self.write("Contents/Info.plist", plistlib.dumps({"SUFeedURL": "https://example.org/feed.xml"},
                                                       fmt=plistlib.FMT_BINARY))
        (self.app / "Contents/Frameworks/Sparkle.framework").mkdir(parents=True)
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Contents/Frameworks/Sparkle.framework", result.stderr)
        self.assertIn("Contents/Info.plist", result.stderr)

    def test_rejects_in_app_purchase_apis_and_configuration(self):
        self.write("Info.plist", plistlib.dumps({"CFBundleExecutable": "Fixture"}))
        self.write("Frameworks/Plugin.framework/Plugin", b"$s8StoreKit7ProductV8purchase7options")
        self.write("PlugIns/Widget.appex/Widget", b"SKPaymentQueue")
        self.write("Products.storekit", b"{}")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        for path in ("Plugin.framework/Plugin", "Widget.appex/Widget", "Products.storekit"):
            self.assertIn(path, result.stderr)

    def test_rejects_ascii_and_utf16_links_in_bundle_resources(self):
        self.write("Contents/Info.plist", plistlib.dumps({"CFBundleExecutable": "Fixture"}))
        self.write("Contents/Resources/settings.qml", b"https://BUY.STRIPE.COM/check")
        self.write("Contents/Resources/program.dll",
                   b"\0" * (1024 * 1024 - 7) + "https://buymeacoffee.com/owner".encode("utf-16-le"))
        self.write("Contents/Resources/labels.plist",
                   plistlib.dumps({"link": "https://ko-fi.com/owner".encode("utf-16-be")}, fmt=plistlib.FMT_BINARY))
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        for item in ("settings.qml", "program.dll", "labels.plist"):
            self.assertIn(item, result.stderr)

    def test_missing_bundle_fails_closed(self):
        result = self.check()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Missing app bundle metadata", result.stderr)

    def test_checks_the_ipa_payload_instead_of_an_adjacent_app(self):
        package = self.directory / "Fixture.ipa"
        with ZipFile(package, "w") as archive:
            archive.writestr("Payload/Fixture.app/Info.plist", plistlib.dumps({"CFBundleExecutable": "Fixture"}))
            archive.writestr("Payload/Fixture.app/Fixture", "$s8StoreKit7ProductV8purchase7options")
        result = self.check(package)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("in-app purchase", result.stderr)

    def test_upload_requires_the_exact_bundle_version_and_build_in_the_archive(self):
        package = self.directory / "Fixture.ipa"
        with ZipFile(package, "w") as archive:
            archive.writestr("Payload/Fixture.app/Info.plist", plistlib.dumps({
                "CFBundleIdentifier": "org.example.fixture", "CFBundleVersion": "23",
                "CFBundleShortVersionString": "2026.1.1"}))
        expected = dict(STORE_EXPECTED_BUNDLE="org.example.fixture", STORE_EXPECTED_VERSION="2026.1.1",
                        STORE_EXPECTED_BUILD="23")
        self.assertEqual(self.check(package, **expected).returncode, 0)
        for key in expected:
            for value in ("other", ""):
                with self.subTest(key=key, value=value):
                    result = self.check(package, **{**expected, key: value})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("CFBundle", result.stderr)

    def test_requires_camera_purpose_for_a_transitive_ipa_reference(self):
        package = self.directory / "Fixture.ipa"
        for purpose in (None, "   ", "Scan a QR code when you select Scan."):
            with self.subTest(purpose=purpose):
                with ZipFile(package, "w") as archive:
                    info = {} if purpose is None else {"NSCameraUsageDescription": purpose}
                    archive.writestr("Payload/Fixture.app/Info.plist", plistlib.dumps(info))
                    archive.writestr("Payload/Fixture.app/Frameworks/Media.framework/Media", CAMERA_BINARY)
                result = self.check(package)
                self.assertEqual(result.returncode, 1 if not (purpose or "").strip() else 0, result.stderr)
                if result.returncode:
                    self.assertIn("NSCameraUsageDescription", result.stderr)
                    self.assertIn("Frameworks/Media.framework/Media", result.stderr)

    def test_camera_extension_cannot_borrow_the_hosts_purpose(self):
        package = self.directory / "Fixture.ipa"
        with ZipFile(package, "w") as archive:
            archive.writestr("Payload/Fixture.app/Info.plist",
                             plistlib.dumps({"NSCameraUsageDescription": "Scan a QR code."}))
            archive.writestr("Payload/Fixture.app/PlugIns/Widget.appex/Info.plist", plistlib.dumps({}))
            archive.writestr("Payload/Fixture.app/PlugIns/Widget.appex/Widget", CAMERA_BINARY)
        result = self.check(package)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("PlugIns/Widget.appex", result.stderr)

    def test_detects_an_unpacked_iphoneos_app(self):
        self.write("Info.plist", plistlib.dumps({"DTPlatformName": "iphoneos"}))
        self.write("Fixture", CAMERA_BINARY)
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("NSCameraUsageDescription", result.stderr)

    def test_rejects_known_unsupported_ios_localization_metadata(self):
        package = self.directory / "Fixture.ipa"
        with ZipFile(package, "w") as archive:
            archive.writestr("Payload/Fixture.app/Info.plist",
                             plistlib.dumps({"CFBundleLocalizations": ["cnr"]}))
            archive.writestr("Payload/Fixture.app/es-419.lproj/InfoPlist.strings", b"")
            archive.writestr("Payload/Fixture.app/de.lproj/de.lproj/InfoPlist.strings", b"")
        result = self.check(package)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("CFBundleLocalizations: cnr", result.stderr)
        self.assertIn("es-419.lproj", result.stderr)
        self.assertIn("de.lproj/de.lproj", result.stderr)

    def test_accepts_flat_native_localizations_and_app_managed_languages(self):
        package = self.directory / "Fixture.ipa"
        with ZipFile(package, "w") as archive:
            archive.writestr("Payload/Fixture.app/Info.plist",
                             plistlib.dumps({"CFBundleLocalizations": ["en", "zh-Hans", "es-MX", "haw"]}))
            for locale in ("en", "zh-Hans", "es-MX", "haw", "Base"):
                archive.writestr(f"Payload/Fixture.app/{locale}.lproj/InfoPlist.strings", b"")
            archive.writestr("Payload/Fixture.app/catalogs/Montenegrin.qm", b"")
        result = self.check(package)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_does_not_require_camera_purpose_for_audio_only_or_resource_strings(self):
        package = self.directory / "Fixture.ipa"
        with ZipFile(package, "w") as archive:
            archive.writestr("Payload/Fixture.app/Info.plist", plistlib.dumps({}))
            archive.writestr("Payload/Fixture.app/Fixture", b"\xcf\xfa\xed\xfe_OBJC_CLASS_$_AVCaptureDevice")
            archive.writestr("Payload/Fixture.app/NotABinary.txt", b"AVCaptureVideoDataOutput")
        self.assertEqual(self.check(package).returncode, 0)

    def mac_app(self):
        self.write("Contents/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": "org.example.fixture", "CFBundleVersion": "1",
            "CFBundleExecutable": "Fixture", "LSApplicationCategoryType": "public.app-category.utilities",
        }))
        executable = self.app / "Contents/MacOS/Fixture"
        executable.parent.mkdir()
        shutil.copy("/usr/bin/true", executable)

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS signing tools")
    def test_signing_failure_leaves_neither_a_partial_nor_an_unsigned_installer(self):
        self.mac_app()
        entitlements = self.directory / "sandbox.plist"
        entitlements.write_bytes(plistlib.dumps({"com.apple.security.app-sandbox": True}))
        subprocess.run(["codesign", "--force", "--sign", "-", "--entitlements", entitlements, self.app],
                       check=True, capture_output=True)
        keychain = self.directory / "job signing.keychain-db"
        keychain.touch()
        # Real productbuild and codesign, no Store credentials or user keychain.
        signer = self.directory / "productsign"
        signer.write_text("""#!/bin/sh
set -eu
test "$1" = --keychain && test "$2" = "$MACOS_SIGNING_KEYCHAIN" || exit 1
test "$3" = --sign && test "$4" = "$INSTALLER_IDENTITY" || exit 1
test -s "$5"
echo partial > "$6"
exit 12
""")
        signer.chmod(0o700)
        before = set(self.directory.rglob("*"))
        result = subprocess.run(["/bin/sh", ROOT / ".github/actions/apple-signing/installer/package.sh"],
                                cwd=self.directory, text=True, capture_output=True,
                                env=dict(PATH=f"{self.directory}:/usr/bin:/bin:/usr/sbin", RUNNER_TEMP=str(self.directory),
                                         APP=str(self.app), BUNDLE_ID="org.example.fixture",
                                         MACOS_SIGNING_KEYCHAIN=str(keychain), INSTALLER_IDENTITY="Installer"))
        self.assertEqual(result.returncode, 12, result.stderr)
        self.assertEqual(set(self.directory.rglob("*")), before)

    @unittest.skipUnless(sys.platform == "darwin", "Apple productbuild and pkgutil are required")
    def test_checks_the_mac_installer_payload(self):
        self.mac_app()
        self.write("Contents/Resources/donation.html", b"https://github.com/sponsors/owner")
        package = self.directory / "Fixture.pkg"
        subprocess.run(["/usr/bin/productbuild", "--component", str(self.app), "/Applications", str(package)],
                       check=True, capture_output=True)
        result = self.check(package)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Contents/Resources/donation.html", result.stderr)
        swapped = self.check(package, STORE_EXPECTED_BUNDLE="org.example.other",
                             STORE_EXPECTED_VERSION="2026.1.1", STORE_EXPECTED_BUILD="1")
        self.assertIn("CFBundleIdentifier", swapped.stderr)

    def test_rejects_an_archive_with_two_top_level_apps(self):
        package = self.directory / "Fixture.ipa"
        with ZipFile(package, "w") as archive:
            for name in ("First", "Second"):
                archive.writestr(f"Payload/{name}.app/Info.plist", b"{}")
        result = self.check(package)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Expected one top-level app, found 2", result.stderr)

    def test_invalid_ipa_fails_closed(self):
        package = self.directory / "Invalid.ipa"
        package.write_bytes(b"not an archive")
        result = self.check(package)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Cannot check Store artifact", result.stderr)

    def test_checks_the_selected_package_before_apple_receives_it(self):
        workflow = (ROOT / ".github/workflows/wc_apple_delivery.yml").read_text().split("\n  upload:")[1]
        gate = workflow.index("uses: $/.github/actions/check-apple-store")
        credentials = workflow.index("API_PRIVATE_KEY:")
        self.assertLess(gate, credentials)
        self.assertLess(credentials, workflow.index("xcrun altool --upload-package"))
        self.assertIn("PACKAGE: app-store-package/${{ inputs.app_name }}.${{ inputs.platform == 'ios' && 'ipa' || 'pkg' }}", workflow)
        self.assertIn("package: ${{ env.PACKAGE }}", workflow)
        self.assertIn('xcrun altool --upload-package "${PACKAGE}"', workflow)
        self.assertIn("STORE_EXPECTED_BUNDLE: ${{ inputs.bundle_id }}", workflow)
        self.assertIn("STORE_EXPECTED_VERSION: ${{ inputs.version }}", workflow)
        self.assertIn("STORE_EXPECTED_BUILD: ${{ needs.candidate.outputs.run || github.run_id }}", workflow)


if __name__ == "__main__":
    unittest.main()
