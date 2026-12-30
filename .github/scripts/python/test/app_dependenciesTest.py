from contextlib import redirect_stderr
import hashlib
import io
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

    def apply(self, version="2.10.0", tool="sparkle"):
        catalog = {tool: {"version": version, "revision": "3" * 40}}
        return subprocess.run([sys.executable, "-I", SCRIPT, "apply"],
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

    def test_no_downgrades(self):
        result = self.apply("2.9.8")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout)
        self.assertIn("2.9.9", self.manifest.read_text())

    def test_unrelated_swift_project_stays_untouched(self):
        self.lock.write_text('{"pins": []}')
        result = self.apply()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout)

    def test_xcode_project_is_discovered_by_its_lock_file(self):
        project = self.root / "Game/Game.xcodeproj"
        lock = project / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
        lock.parent.mkdir(parents=True)
        self.lock.rename(lock)
        url = "https://github.com/sparkle-project/Sparkle"
        manifest = project.parent / "project.yml"
        manifest.write_text(f"url: {url}\n    exactVersion: 2.9.9\n")
        pbx = project / "project.pbxproj"
        pbx.write_text(f'repositoryURL = "{url}";\n\t\t\trequirement = {{\n\t\t\t\tkind = exactVersion;\n\t\t\t\tversion = 2.9.9;')
        result = self.apply()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("2.10.0", lock.read_text())
        self.assertIn("2.10.0", pbx.read_text())
        self.assertIn("2.10.0", manifest.read_text())
        self.assertIn("2.9.9", self.manifest.read_text())

    def test_transitive_sparkle_pin_does_not_change_an_unrelated_package(self):
        self.manifest.write_text('// Sparkle is provided by the wrapper\n.package(url: "https://example.org/other", from: "2.9.9")')
        result = self.apply()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout)
        self.assertIn("2.9.9", self.manifest.read_text())

    def test_equal_versions_change_only_the_declared_dependency(self):
        other = '.package(url: "https://example.org/other", exact: "2.9.9")'
        self.manifest.write_text(self.manifest.read_text() + other)
        data = json.loads(self.lock.read_text())
        data["pins"].append({"identity": "other", "state": {"version": "2.9.9"}})
        self.lock.write_text(json.dumps(data))
        self.assertEqual(0, self.apply().returncode)
        self.assertIn(other, self.manifest.read_text())
        self.assertEqual(["2.10.0", "2.9.9"], [p["state"]["version"] for p in json.loads(self.lock.read_text())["pins"]])

    def test_unmanaged_native_archives_are_not_an_opt_in(self):
        (self.root / "cmake").mkdir()
        (self.root / "cmake/source_archives.json").write_text('{"archives":[{"name":"openssl-3.5.0.tar.gz"}]}')
        result = self.apply("3.5.1", "openssl")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout)

    def test_native_digest_follows_only_its_archive_and_rejects_drift(self):
        (self.root / ".github").mkdir()
        (self.root / ".github/app-dependencies.json").write_text(json.dumps({"openssl": {"sources": {
            "sha256": ["openssl-{version}.tar.gz "], "version": ["openssl-"]}}}))
        archive = self.root / "sources"
        archive.write_text("openssl-3.5.0.tar.gz " + "a" * 64 + "\nother-3.5.0.tar.gz " + "a" * 64)
        for digest, expected in [("b", 0), ("b", 0), ("c", 1)]:
            result = subprocess.run([sys.executable, "-I", SCRIPT, "apply"], cwd=self.root, capture_output=True,
                                    input=json.dumps({"openssl": {"version": "3.5.1", "sha256": digest * 64}}), text=True)
            self.assertEqual(expected, result.returncode, result.stderr)
            self.assertEqual("openssl-3.5.1.tar.gz " + "b" * 64 + "\nother-3.5.0.tar.gz " + "a" * 64, archive.read_text())

    def test_refuse_moved_tag_and_invalid_version(self):
        for version in ["2.9.9", "2.10.0-beta", "2.10.0\nbad"]:
            self.assertNotEqual(0, self.apply(version).returncode)
        self.assertIn("2.9.9", self.manifest.read_text())

    def test_inconsistent_manifest_fails_before_writing_lock(self):
        self.manifest.write_text(self.manifest.read_text().replace("2.9.9", "2.9.8"))
        self.assertNotEqual(0, self.apply().returncode)
        self.assertIn("2.9.9", self.lock.read_text())

    def test_signed_mac_packages_advance_sparkle_and_checksum_together(self):
        setup = self.root / ".github/actions/apple-signing/sparkle/action.yml"
        setup.parent.mkdir(parents=True)
        setup.write_text("  version=2.10.0\n  sha256=" + "a" * 64 + "\n")
        self.lock.unlink()
        for version, status in [("2.11.0", 0), ("2.11.0", 0), ("2.11.0", 1)]:
            digest = ("b" if status == 0 else "c") * 64
            result = subprocess.run([sys.executable, "-I", SCRIPT, "apply"],
                                    input=json.dumps({"sparkle": {"version": version, "binary_sha256": digest}}),
                                    cwd=self.root, text=True, capture_output=True)
            self.assertEqual(status, result.returncode, result.stderr)
            self.assertEqual("  version=2.11.0\n  sha256=" + "b" * 64 + "\n", setup.read_text())

    def test_qt_patch_changes_only_the_sdk_selection(self):
        (self.root / ".github").mkdir()
        (self.root / ".github/app-dependencies.json").write_text('{"qt":{"tools/qt-version":{"version":[""]}}}')
        sdk = self.root / "tools/qt-version"
        sdk.parent.mkdir()
        sdk.write_text("6.12.1\n")
        result = self.apply("6.12.2", "qt")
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
        pages = {
            "README.md": b"`xcode-27` or `xcode-27-xlarge` and `xcode-28`",
            "xcode-27-arm64-Readme.md": b"| 27.3 | 27C47 | /Applications/Xcode_27.3.app |",
            "xcode-28-arm64-Readme.md": b"| 28 RC | 28A12 | /Applications/Xcode_28.app |",
        }
        resolve = runpy.run_path(str(SCRIPT))["resolve_xcode"]

        def release(*titles):
            items = "".join(f"<item><title>{t}</title></item>" for t in titles)
            pages["rss"] = f"<rss><channel>{items}</channel></rss>".encode()
            return resolve(lambda url: pages.get(Path(url).name) or self.fail(url))

        titles = ["Xcode 27.3 (27C47)", "Xcode 28 beta (28A12)", "Xcode 28 (28A13)", "Xcode 29 (29A10)"]
        self.assertEqual(release(*titles), {"xcode": {"version": "27"}})
        self.assertEqual(release(*titles, "Xcode 28 (28A12)"), {"xcode": {"version": "28"}})
        with redirect_stderr(io.StringIO()) as log:
            pages.clear()
            self.assertEqual(release("Xcode 28 beta (28A12)"), {})
            pages["README.md"] = b"unavailable"
            self.assertEqual(release(*titles), {})
            self.assertIn("Keeping existing labels", log.getvalue())

    def test_invalid_xcode_major_is_rejected_before_updating(self):
        self.assertNotEqual(self.apply("28; invalid", "xcode").returncode, 0)
