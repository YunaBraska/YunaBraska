"""Exercise release decisions on real Git history without publishing packages."""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest

WORKFLOWS = Path(__file__).resolve().parents[3] / "workflows"


def jobs(file):
    return json.loads(subprocess.check_output([
        "ruby", "-ryaml", "-rjson", "-e",
        'puts JSON.generate(YAML.safe_load(File.read(ARGV[0]), aliases: true).fetch("jobs"))',
        WORKFLOWS / f"wc_{file}.yml"]))


class PackageDelivery(unittest.TestCase):
    def test_only_qualified_java_builds_publish_and_registries_cannot_block_github(self):
        flow = jobs("java_delivery")
        self.assertEqual("build", jobs("java_release")["native"]["needs"])
        self.assertEqual("build", flow["github"]["needs"])
        self.assertEqual(["build", "github"], flow["distribute"]["needs"])
        self.assertIn("needs.github.result == 'success'", flow["distribute"]["if"])
        self.assertIn("needs.build.outputs.dry_run == 'true'", flow["distribute"]["if"])
        self.assertIn("needs.build.outputs.dry_run == 'false'", flow["github"]["if"])
        self.assertIn("github.event.repository.default_branch", flow["distribute"]["if"])
        self.assertIn("endsWith(needs.build.outputs.version, '-SNAPSHOT')", flow["distribute"]["if"])
        flow = jobs("java_publish")
        for target in ("central", "packages", "docker"):
            job = flow[target]
            self.assertNotIn("needs", job)
            self.assertIn("inputs.", job["if"])
            self.assertNotEqual("write", job["permissions"].get("contents"))
        self.assertEqual(["central"], [k for k, v in flow.items() if "secrets" in v])

    def test_date_versions_come_from_the_same_action_as_app_versions(self):
        for kind in ("java", "dotnet"):
            job, = jobs(kind + "_build_common").values()
            self.assertEqual("$/.github/actions/app-version",
                             next(s["uses"] for s in job["steps"] if s.get("id") == "date_info"))

    def test_java_release_decision_respects_branch_tags_and_existing_upstream_versions(self):
        plan = jobs("java_release")["plan"]
        step = next(s for s in plan["steps"] if s.get("id") == "release_info")
        with tempfile.TemporaryDirectory() as work:
            def git(*args):
                subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                               cwd=work, check=True)

            git("init", "-q", "-b", "main")
            git("commit", "-qm", "base", "--allow-empty")
            git("tag", "2.12.0")
            for version, force, branch, expected in [
                    ("", "false", "main", "true"), ("", "true", "main", "false"),
                    ("", "true", "feature", "true"), ("2.12.0", "true", "main", "true"),
                    ("2.12.1", "false", "main", "false")]:
                out = Path(work) / "output"
                result = subprocess.run(["sh", "-ec", step["run"]], cwd=work, capture_output=True, text=True,
                    env={**os.environ, "GITHUB_OUTPUT": str(out), "GITHUB_REF": "refs/heads/" + branch,
                         "DEFAULT_BRANCH": "main", "INVALID_UPSTREAM": "false", "STABLE": "true", "FORCE": force,
                         "UPSTREAM_VERSION": version, "LATEST_TAG": "2.12.0"})
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertIn("dry_run=" + expected, out.read_text().splitlines())
                out.unlink()
            result = subprocess.run(["sh", "-ec", step["run"]], cwd=work, capture_output=True, text=True,
                                    env={"INVALID_UPSTREAM": "true", "GITHUB_OUTPUT": str(out)})
            self.assertNotEqual(0, result.returncode)
            self.assertIn("Invalid upstream version", result.stderr)
            self.assertFalse(out.exists())
