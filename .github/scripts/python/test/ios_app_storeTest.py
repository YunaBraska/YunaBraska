from datetime import datetime, timezone
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[4]


class IosAppStoreWorkflowTest(unittest.TestCase):
    def test_completed_snapshots_queue_for_delivery_without_replacing_a_waiting_build(self):
        workflow = (ROOT / ".github/workflows/wc_apple_testflight.yml").read_text()
        self.assertIn("\nconcurrency:\n  group: apple-testflight\n  queue: max\n", workflow)
        self.assertNotIn("cancel-in-progress: true", workflow)

    def test_internal_snapshot_uses_utc_date_and_cannot_submit_or_publish(self):
        workflow = (ROOT / ".github/workflows/wc_apple_testflight.yml").read_text()
        self.assertIn("uses: $/.github/actions/app-version", workflow)
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertIn("github.event_name == 'push' || github.event_name == 'workflow_dispatch'", workflow)
        self.assertIn("if: inputs.ios", workflow)
        for platform in ("macos", "ios"):
            self.assertIn(f"uses: ./.github/workflows/wc_{platform}_app_store.yml", workflow)
        self.assertEqual(workflow.count("uses: ./.github/workflows/wc_macos_app_store_upload.yml"), 2)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("gh release", workflow)

    def setUp(self):
        self.workflow = (ROOT / ".github/workflows/wc_ios_app_store.yml").read_text(encoding="utf-8")

    def test_packages_one_signed_iphone_and_ipad_app(self):
        for required in (
            "IOS_DISTRIBUTION_CERTIFICATE",
            "IOS_APP_STORE_PROFILE",
            "scripts/package-ios-app-store.sh",
            "dist/app-store/${APP_NAME}.ipa",
            'xcrun lipo "${app}/${executable}" -verify_arch arm64',
            "UIDeviceFamily:0",
            "UIDeviceFamily:1",
            "codesign --verify --deep --strict",
            "ios-app-store-package",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.workflow)

    def test_profile_and_signed_app_must_match_the_registered_identifier(self):
        self.assertIn('test "${profile_identifier}" = "${team_id}.${BUNDLE_ID}"', self.workflow)
        self.assertIn('test "${signed_identifier}" = "${TEAM_ID}.${BUNDLE_ID}"', self.workflow)
        self.assertIn('test "$(/usr/libexec/PlistBuddy -c \'Print :CFBundleIdentifier\' "${plist}")" = "${BUNDLE_ID}"', self.workflow)

    def test_mobile_mac_and_swift_use_the_current_xcode_runner_without_losing_intel(self):
        for name in ("ios_app_store", "macos_app_store", "macos_app_store_upload", "swift_build_common"):
            workflow = (ROOT / f".github/workflows/wc_{name}.yml").read_text()
            with self.subTest(workflow=name):
                self.assertIn("runs-on: xcode-27", workflow)
        cpp = (ROOT / ".github/workflows/wc_cpp_macos_build.yml").read_text()
        self.assertIn('["xcode-27", "macos-15-intel"]', cpp)

    def select(self, feed, installations):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        candidates = []
        for name, version, build in installations:
            app = Path(directory.name) / f"{name}.app/Contents"
            developer = app / "Developer"
            (developer / "usr/bin").mkdir(parents=True)
            (developer / "usr/bin/xcodebuild").touch()
            (app / "version.plist").write_bytes(plistlib.dumps({
                "CFBundleShortVersionString": version, "ProductBuildVersion": build
            }))
            candidates.append(developer)
        command = [sys.executable, ROOT / ".github/actions/apple-toolchain/select-xcode.py", *candidates]
        return subprocess.run(command, input=feed, text=True, capture_output=True)

    def test_apple_build_number_confirms_a_final_release_even_under_a_candidate_name(self):
        result = self.select("""<rss><channel>
            <item><title>Xcode 28 beta (28A5000a)</title></item>
            <item><title>Xcode 27.3 (27C47)</title></item>
            <item><title>Xcode 27.3 RC (27C47)</title></item>
            <item><title>Xcode 27.2 (27B52)</title></item>
        </channel></rss>""", [
            ("Xcode_27.2", "27.2", "27B52"),
            ("Xcode_27.3_Release_Candidate", "27.3", "27C47"),
            ("Xcode_28_beta", "28", "28A5000a")])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Xcode_27.3_Release_Candidate.app", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_new_release_missing_from_runner_warns_and_uses_newest_stable_installation(self):
        result = self.select("""<rss><channel>
            <item><title>Xcode 27.9 (27I50)</title></item>
            <item><title>Xcode 27.11 (27K42)</title></item>
        </channel></rss>""", [
            ("Xcode_27.9", "27.9", "27I50"),
            ("Xcode_27.10", "27.10", "27J60"),
            ("Xcode_27.11_RC", "27.11", "27K41")])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Xcode_27.10.app", result.stdout)
        self.assertIn("::warning::", result.stderr)
        self.assertIn("27.11", result.stderr)
        self.assertIn("27.10", result.stderr)

    def test_offline_selection_accepts_stable_builds_ending_in_a_letter(self):
        for feed in ("", "<html>unavailable</html>", "<rss>", '<?xml version="1.0" encoding="invalid"?><rss/>'):
            with self.subTest(feed=feed):
                result = self.select(feed, [("Xcode", "27.0", "27A266a"), ("Xcode_28_beta", "28", "28A5000a")])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Xcode.app", result.stdout)

    def test_multiline_installation_path_cannot_add_job_environment_variables(self):
        result = self.select("", [("Xcode_27.3\nOTHER=value", "27.3", "27C47"), ("Xcode", "27.2", "27B52")])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Xcode.app", result.stdout)
        self.assertNotIn("OTHER", result.stdout)

    def test_no_stable_xcode_explains_the_missing_tool(self):
        result = self.select("", [("Xcode_28_beta", "28", "28A5000a")])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stable Xcode", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_apple_builds_select_xcode_for_the_job_only(self):
        action = (ROOT / ".github/actions/apple-toolchain/action.yml").read_text()
        self.assertIn("DEVELOPER_DIR=", action)
        self.assertIn('>> "$GITHUB_ENV"', action)
        for command in ("setup-xcode@", "sudo", "xcode-select --switch", "xcode-select -s"):
            self.assertNotIn(command, action)

    def test_apple_builds_use_the_same_stable_toolchain_and_marketing_version(self):
        for name in ("ios_app_store", "macos_app_store", "swift_build_common", "cpp_macos_build"):
            workflow = (ROOT / f".github/workflows/wc_{name}.yml").read_text()
            with self.subTest(worker=name):
                self.assertIn("uses: $/.github/actions/apple-toolchain", workflow)
                self.assertNotIn("/Applications/Xcode_", workflow)
                if name != "cpp_macos_build":
                    self.assertIn("uses: $/.github/actions/app-version", workflow)

    def test_date_version_has_one_spelling_and_no_future_or_snapshot(self):
        command = [sys.executable, ROOT / ".github/actions/app-version/version.py"]
        now = datetime.now(timezone.utc).date()
        actual = subprocess.check_output(command, text=True).strip()
        today = datetime.now(timezone.utc).date()
        self.assertIn(actual, {f"version={d.year}.{d.month}.{d.day}" for d in (now, today)})
        self.assertEqual(subprocess.check_output(command + ["2024.2.29"], text=True), "version=2024.2.29\n")
        for value in ("", "1.0.0", "v2024.3.1", "2024.02.29", "2025.2.29", "2025.4.31",
                      "9999.1.1", "2025.3.1-SNAPSHOT", "2025.2.1\nversion=anything"):
            with self.subTest(value=value):
                result = subprocess.run(command + [value], text=True, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
