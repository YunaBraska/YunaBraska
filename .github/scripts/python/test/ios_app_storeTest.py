from pathlib import Path
from datetime import date
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[4]


class IosAppStoreWorkflowTest(unittest.TestCase):
    def test_completed_snapshots_queue_for_delivery_without_replacing_a_waiting_build(self):
        workflow = (ROOT / ".github/workflows/wc_apple_testflight.yml").read_text()
        self.assertIn("\nconcurrency:\n  group: apple-testflight\n  queue: max\n", workflow)
        self.assertNotIn("cancel-in-progress: true", workflow)

    def test_internal_snapshot_uses_utc_date_and_cannot_submit_or_publish(self):
        workflow = (ROOT / ".github/workflows/wc_apple_testflight.yml").read_text()
        command = next(line.strip() for line in workflow.splitlines() if line.strip().startswith("date -u "))
        value = subprocess.check_output(["sh", "-c", command.split(" >>")[0]], text=True).strip()
        self.assertRegex(value, r"^version=[0-9]{4}\.[1-9][0-9]?\.[1-9][0-9]?$")
        date(*map(int, value.removeprefix("version=").split(".")))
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

    def test_requires_a_three_component_store_version(self):
        self.assertIn("Store version must contain three numeric components.", self.workflow)
        self.assertIn("^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$", self.workflow)


if __name__ == "__main__":
    unittest.main()
