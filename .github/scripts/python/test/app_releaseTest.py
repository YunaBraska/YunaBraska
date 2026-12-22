"""Exercise the same date and publication entry point used by app workflows."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

VERSION = Path(__file__).resolve().parents[3] / "actions/app-version/version.py"


class ChocolateyMetadataTest(unittest.TestCase):
    def test_publisher_requests_every_github_field_it_reads(self):
        workflow = (VERSION.parents[2] / "workflows/wc_chocolatey_publish.yml").read_text()
        for variable in ("release", "repo"):
            query = re.search(rf"\${variable} = gh {variable} view .*?--json ([\w,]+)", workflow)
            self.assertIsNotNone(query, variable)
            used = set(re.findall(rf"\${variable}\.(\w+)", workflow))
            self.assertEqual(used - set(query[1].split(",")), set(), variable)


class AppReleaseTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.change("Sources/app.swift")
        gh = self.root / ".git/gh"
        gh.write_text("""#!/bin/sh
set -eu
case "$2" in
  repos/owner/app/releases*) printf '%s\\n' "$RELEASE" ;;
  repos/owner/app/git/matching-refs/tags/*) printf '%s\\n' "$TAG" ;;
  *) exit 2 ;;
esac
exit "$STATUS"
""")
        gh.chmod(0o700)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def change(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("changed")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def decide(self, request="auto", error=False, **values):
        env = dict(os.environ, PATH=str(self.root / ".git") + os.pathsep + os.environ["PATH"],
                   GITHUB_REF="refs/heads/main", DEFAULT_BRANCH="main", GITHUB_REPOSITORY="owner/app",
                   GITHUB_SHA=self.git("rev-parse", "HEAD"), RELEASE_REQUEST=request,
                   RELEASE="", TAG="", STATUS="0")
        env.update(values)
        result = subprocess.run([sys.executable, VERSION], cwd=self.root, env=env, text=True, capture_output=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("release=true", result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())

    def test_only_product_changes_release_unless_forced(self):
        self.assertEqual(self.decide()["release"], "true")
        self.git("tag", "2024.2.29")
        for file in ("Tests/AppTests.swift", "scripts/test-package.sh", "scripts/test-native-store-packaging.cjs",
                     "docs/Page/index.md", "docs/Page/_config.yml", ".github/workflows/release.yml", "README.md"):
            self.change(file)
        self.assertEqual(self.decide()["release"], "false")
        self.assertEqual(self.decide("force")["release"], "true")
        self.git("mv", "Sources/app.swift", "docs/old.md")
        self.git("commit", "-qm", "remove code")
        self.assertEqual(self.decide()["release"], "true")

    def test_packaging_script_still_releases_alongside_tests(self):
        self.git("tag", "2024.2.29")
        self.change("scripts/test-package.sh")
        self.change("scripts/package.sh")
        self.assertEqual(self.decide()["release"], "true")

    def test_shipping_inputs_and_invalid_historical_tags(self):
        self.git("tag", "2024.2.29")
        self.change("docs/Page/_data/oauth.yml")
        self.git("tag", "1.0.0")
        self.git("tag", "2024.02.29")
        self.assertEqual(self.decide()["release"], "true")

    def test_force_never_replaces_a_tag_or_release(self):
        version = self.decide()["version"]
        for collision in (dict(RELEASE=version), dict(TAG="refs/tags/" + version)):
            self.assertEqual(self.decide("force", **collision)["release"], "false")
        self.git("tag", version)
        self.assertEqual(self.decide("force")["release"], "false")

    def test_non_default_ref_never_publishes_and_errors_are_not_absence(self):
        self.assertEqual(self.decide("force", DEFAULT_BRANCH="trunk", STATUS="1")["release"], "false")
        self.assertEqual(self.decide(DEFAULT_BRANCH="trunk", GITHUB_REF="refs/heads/trunk")["release"], "true")
        self.decide(error=True, STATUS="1")
        self.decide(error=True, GITHUB_SHA="0" * 40)
        self.decide("invalid", error=True)
        self.git("tag", "2024.1.1")
        self.git("update-ref", "refs/heads/topic", "HEAD")
        (self.root / ".git/shallow").write_text(self.git("rev-parse", "HEAD") + "\n")
        self.decide(error=True)
