import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


WORKFLOW = Path(__file__).resolve().parents[3] / "workflows/wc_app_changes.yml"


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

    def only_docs(self, head):
        output = self.root / ".git/output"
        output.write_text("")
        script = textwrap.dedent(WORKFLOW.read_text().split("run: |\n", 1)[1].split("\n      - ", 1)[0])
        subprocess.run(["sh", "-ec", script], cwd=self.root, check=True,
                       env=dict(os.environ, GITHUB_OUTPUT=str(output), BASE=self.base, HEAD_SHA=head))
        return "docs_only=true" in output.read_text()

    def test_only_site_and_store_documents_can_skip_build(self):
        for name in ("README.md", "docs/Page/index.md", "docs/site/privacy.md", "docs/app-store/metadata.md"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("text")
        self.assertTrue(self.only_docs(self.commit()))
        (self.root / "source.swift").unlink()
        self.assertFalse(self.only_docs(self.commit()))

    def test_site_configuration_used_by_the_packager_is_not_pure_documentation(self):
        path = self.root / "docs/Page/_config.yml"
        path.parent.mkdir(parents=True)
        path.write_text("oauth_client_id: https://example.invalid/")
        self.assertFalse(self.only_docs(self.commit()))

    def test_renaming_code_into_docs_still_builds(self):
        (self.root / "source.swift").rename(self.root / "README.md")
        self.assertFalse(self.only_docs(self.commit()))

    def test_packaged_licenses_and_unknown_comparisons_still_build(self):
        self.assertFalse(self.only_docs("unknown"))
        license_path = self.root / "docs/third-party/license.txt"
        license_path.parent.mkdir(parents=True)
        license_path.write_text("license")
        self.assertFalse(self.only_docs(self.commit()))
