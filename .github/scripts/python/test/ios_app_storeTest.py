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

    def test_shared_apple_jobs_use_the_same_runner_as_the_store_test(self):
        workflows = ROOT / ".github/workflows"
        runner = next(line.split()[-1] for line in (workflows / "test-ios-app-store.yml").read_text().splitlines()
                      if line.strip().startswith("runs-on:"))
        self.assertRegex(runner, r"^xcode-[1-9][0-9]*$")
        for name in ("ios_app_store", "macos_app_store", "macos_app_store_upload", "swift_build_common"):
            with self.subTest(workflow=name):
                self.assertIn(f"runs-on: {runner}\n", (workflows / f"wc_{name}.yml").read_text())
        self.assertIn(f'["{runner}", "macos-15-intel"]', (workflows / "wc_cpp_macos_build.yml").read_text())

    def test_only_stable_installations_are_selected_by_version_in_an_offline_job(self):
        with tempfile.TemporaryDirectory() as root:
            script = ROOT / ".github/actions/apple-toolchain/select-xcode.py"
            candidates = []
            for name, version, kind in [("Xcode_28", "28", "Beta"), ("Xcode_27.9", "27.9", "GM"),
                                        ("Xcode_27.10_Release_Candidate", "27.10", "GM"),
                                        ("Xcode_30\nOTHER=1", "30", "GM")]:
                app = Path(root) / f"{name}.app/Contents"
                developer = app / "Developer"
                (developer / "usr/bin").mkdir(parents=True)
                (developer / "usr/bin/xcodebuild").touch()
                (app / "version.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
                (app / "Resources").mkdir()
                (app / "Resources/LicenseInfo.plist").write_bytes(plistlib.dumps({"licenseType": kind}))
                candidates.append(developer)
            command = [sys.executable, "-I", script]
            result = subprocess.run(command + candidates, text=True, capture_output=True, check=True)
            self.assertEqual(result.stdout.strip(), str(candidates[2].resolve()))
            unavailable = subprocess.run(command + candidates[:1], text=True, capture_output=True)
            self.assertNotEqual(unavailable.returncode, 0)
            self.assertIn("stable Xcode", unavailable.stderr)

    def test_apple_builds_use_the_brewfile_without_installing_or_upgrading(self):
        workflow = (ROOT / ".github/workflows/wc_swift_build_common.yml").read_text()
        commands = [line.strip() for line in workflow.splitlines() if "brew bundle " in line]
        self.assertEqual(commands, ["brew bundle check --no-upgrade --verbose",
                                    "tools=$(brew bundle exec -- /usr/bin/printenv PATH)"])
        self.assertIn('export PATH="$tools:$PATH"', workflow)
        self.assertIn("if test -f Brewfile; then", workflow)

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
