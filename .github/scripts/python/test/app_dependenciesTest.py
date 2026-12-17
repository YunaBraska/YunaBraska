import hashlib
import json
from pathlib import Path
import runpy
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

    def test_only_apple_releases_present_on_a_listed_github_image_qualify(self):
        images = {
            "README.md": "`xcode-27` or `xcode-27-xlarge` and `xcode-28`",
            "images/macos/xcode-27-arm64-Readme.md": "| 27.3 | 27C47 | /Applications/Xcode_27.3.app |",
            "images/macos/xcode-28-arm64-Readme.md": "| 28 RC | 28A12 | /Applications/Xcode_28.app |",
        }
        select = runpy.run_path(str(SCRIPT))["xcode_runner"]
        titles = ["Xcode 27.3 (27C47)", "Xcode 28 beta (28A12)", "Xcode 28 (28A13)", "Xcode 29 (29A10)"]
        self.assertEqual(select(titles, images.__getitem__), "27")
        titles.append("Xcode 28 (28A12)")
        self.assertEqual(select(titles, images.__getitem__), "28")
        self.assertIsNone(select([], images.__getitem__))
        self.assertIsNone(select(titles, lambda path: "unavailable"))

    def test_maintenance_moves_all_shared_apple_jobs_together_only_on_upgrade(self):
        workflows = self.root / ".github/workflows"
        workflows.mkdir(parents=True)
        for path in (SCRIPT.parents[1] / "workflows").glob("*.yml"):
            if ".github/actions/apple-toolchain" in path.read_text():
                (workflows / path.name).write_text(path.read_text())
        old = (workflows / "test-ios-app-store.yml").read_text().split("runs-on: xcode-")[1].splitlines()[0]
        untouched = workflows / "other.yml"
        untouched.write_text(f"jobs:\n  other:\n    runs-on: xcode-{old}\n")
        before = {p: p.read_text() for p in workflows.iterdir()}

        def refresh(major):
            return subprocess.run([sys.executable, "-I", SCRIPT, "apply", "YunaBraska/YunaBraska"],
                                  input=json.dumps({"xcode": {"version": str(major)}}), cwd=self.root,
                                  text=True, capture_output=True)

        self.assertNotEqual(refresh("28; invalid").returncode, 0)
        new = int(old) + 1
        result = refresh(new)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(set(result.stdout.splitlines()), {str(p.relative_to(self.root)) for p in before if p != untouched})
        for path, data in before.items():
            expected = data if path == untouched else data.replace(f"xcode-{old}", f"xcode-{new}")
            self.assertEqual(expected, path.read_text())
        for major in [new, old]:
            repeat = refresh(major)
            self.assertEqual((repeat.returncode, repeat.stdout), (0, ""))
