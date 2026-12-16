import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "app-dependencies.py"


class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manifest = self.root / "Package.swift"
        self.manifest.write_text('.package(url: "https://github.com/sparkle-project/Sparkle", exact: "2.9.9")\n')
        self.lock = self.root / "Package.resolved"
        self.lock.write_text(json.dumps({"originHash": "1" * 64, "pins": [
            {"identity": "sparkle", "state": {"version": "2.9.9", "revision": "2" * 40}}
        ]}))

    def apply(self, version="2.10.0", repo="pearch_ha"):
        catalog = {"sparkle": {"version": version, "revision": "3" * 40}}
        return subprocess.run([sys.executable, "-I", SCRIPT, "apply", "YunaBraska/" + repo],
                              input=json.dumps(catalog), cwd=self.root, text=True, capture_output=True)

    def test_swift_pin_revision_and_origin_move_together_once(self):
        result = self.apply()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("2.10.0", self.manifest.read_text())
        data = json.loads(self.lock.read_text())
        self.assertEqual(hashlib.sha256(self.manifest.read_bytes()).hexdigest(), data["originHash"])
        self.assertEqual({"version": "2.10.0", "revision": "3" * 40}, data["pins"][0]["state"])
        repeat = self.apply()
        self.assertEqual(0, repeat.returncode)
        self.assertEqual("", repeat.stdout)

    def test_no_downgrades_or_unrelated_repositories(self):
        for result in [self.apply("2.9.8"), self.apply(repo="another")]:
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("", result.stdout)
        self.assertIn("2.9.9", self.manifest.read_text())

    def test_refuse_moved_tag_and_invalid_version(self):
        for version in ["2.9.9", "2.10.0-beta", "2.10.0\nbad"]:
            self.assertNotEqual(0, self.apply(version).returncode)
        self.assertIn("2.9.9", self.manifest.read_text())

    def test_inconsistent_manifest_fails_before_writing_lock(self):
        self.manifest.write_text('exact: "2.9.8"')
        self.assertNotEqual(0, self.apply().returncode)
        self.assertIn("2.9.9", self.lock.read_text())

    def test_qt_patch_changes_only_the_sdk_selection(self):
        sdk = self.root / "tools/qt-version"
        sdk.parent.mkdir()
        sdk.write_text("6.12.1\n")
        result = subprocess.run([sys.executable, "-I", SCRIPT, "apply", "YunaBraska/Viamiora"],
                                input='{"qt":{"version":"6.12.2"}}', cwd=self.root, text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("tools/qt-version\n", result.stdout)
        self.assertEqual("6.12.2\n", sdk.read_text())

    def test_never_follow_symlinks_or_partially_update(self):
        target = self.root / "untouched"
        self.manifest.rename(target)
        self.manifest.symlink_to(target)
        self.assertNotEqual(0, self.apply().returncode)
        self.assertIn("2.9.9", target.read_text())
        self.assertIn("2.9.9", self.lock.read_text())
