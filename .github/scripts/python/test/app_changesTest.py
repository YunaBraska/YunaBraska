import json
import os
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest


ACTIONS = Path(__file__).resolve().parents[3] / "actions"


class AppChangesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.root / "source.swift").write_text("code")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "fixture")
        return self.git("rev-parse", "HEAD")

    def jobs(self, head, extra=""):
        summary = self.root / ".git/scope.md"
        result = subprocess.check_output([sys.executable, ACTIONS / "app-version/changes.py", self.base, head],
                                         cwd=self.root, env=dict(os.environ, EXTRA_CHECKS=extra,
                                                                 GITHUB_STEP_SUMMARY=str(summary)), text=True)
        jobs = json.loads(result)
        self.assertEqual(summary.read_text().splitlines()[-1], "## 🔎 Scope · " + " + ".join(jobs))
        return set(jobs)

    def only_docs(self, head):
        return self.jobs(head) == {"pages"}

    def test_only_site_and_store_documents_can_skip_build(self):
        for name in ("README.md", "docs/Page/index.md", "docs/site/privacy.md", "docs/app-store/metadata.md"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("text")
        self.assertTrue(self.only_docs(self.commit()))
        (self.root / "source.swift").unlink()
        self.assertFalse(self.only_docs(self.commit()))

    def test_preview_setting_only_builds_pages_but_oauth_and_code_need_both(self):
        path = self.root / "docs/Page/_config.yml"
        path.parent.mkdir(parents=True)
        path.write_text("room_links_preview: true")
        self.assertTrue(self.only_docs(self.commit()))
        (path.parent / "_data").mkdir()
        (path.parent / "_data/oauth.yml").write_text("oauth_client_id: https://example.invalid/")
        self.assertEqual(self.jobs(self.commit()), {"pages", "build"})

    def test_selects_optional_checks_on_mixed_changes(self):
        (self.root / "README.md").touch()
        (self.root / "source.swift").write_text("updated")
        extra = "ui *\nwindows *.cpp\napi source.swift"
        self.assertEqual(self.jobs(self.commit(), extra), {"pages", "build", "ui", "api"})

    def test_gate_requires_exact_evidence_even_for_skipped_jobs(self):
        for required, results, passed in [
            (["pages"], ["success", "skipped"], True),
            (["build"], ["skipped", "success"], True),
            (["pages", "build"], ["success", "success"], True),
            (["pages", "build"], ["success", "skipped"], False),
            (["pages"], ["failure", "skipped"], False),
            (["pages"], ["skipped", "skipped"], False),
            (["pages"], [None, "skipped"], False),
            (["pages", "build"], ["cancelled", "success"], False),
            (["build"], ["skipped", "cancelled"], False),
            (["build", "ui"], ["skipped", "success"], False),
            ([], ["skipped", "skipped"], False),
        ]:
            with self.subTest(required=required, results=results):
                outputs = {"required": json.dumps(required)}
                if results[0]:
                    outputs["preview"] = results[0]
                needs = {"scope": {"result": "success", "outputs": outputs}, "build": {"result": results[1]}}
                for scope in ("success", "failure"):
                    needs["scope"]["result"] = scope
                    result = subprocess.run([sys.executable, ACTIONS / "app-check/check.py"],
                                            env=dict(os.environ, NEEDS=json.dumps(needs)), capture_output=True)
                    self.assertEqual(result.returncode == 0, passed and scope == "success", result.stderr)

    def test_renaming_code_into_docs_still_builds(self):
        (self.root / "source.swift").rename(self.root / "README.md")
        self.assertFalse(self.only_docs(self.commit()))

    def test_packaged_licenses_and_unknown_comparisons_still_build(self):
        self.assertFalse(self.only_docs("unknown"))
        license_path = self.root / "docs/third-party/license.txt"
        license_path.parent.mkdir(parents=True)
        license_path.write_text("license")
        self.assertFalse(self.only_docs(self.commit()))
