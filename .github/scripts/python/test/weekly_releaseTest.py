"""Exercise the actual scheduled guard and release handoff using the GitHub CLI boundary."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

WORKFLOW = Path(__file__).resolve().parents[3] / "workflows/weekly-releases.yml"


class WeeklyRelease(unittest.TestCase):
    def test_weekly_git_never_embeds_credentials_in_clone_urls(self):
        for path in WORKFLOW.parent.glob("weekly-*.yml"):
            self.assertNotIn("@github.com/", path.read_text(), path.name)

    def test_compare_without_checkout_preserves_app_release_rules(self):
        repo = self.root / "source"
        repo.mkdir()
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                           cwd=repo, check=True)
        git("init", "-q", "--initial-branch=main")
        git("config", "uploadpack.allowFilter", "true")
        git("config", "--file", str(self.root / "config"), f"url.{repo.as_uri()}.insteadOf", "https://github.com/YunaBraska/podlord.git")
        (self.root / "releases.tsv").write_text("YunaBraska/podlord\tmain\t.github/workflows/release.yml\n")
        for file in (".github/workflows/product-pages.yml", "docs/Page/index.md", "docs/Page/_data/oauth.yml"):
            path = repo / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            git("add", ".")
            git("commit", "-qm", file)
            if file.startswith(".github"):
                git("tag", "2026.1.1")
                continue
            result = self.step("dispatch", GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=str(self.root / "config"),
                               GITHUB_WORKSPACE=str(WORKFLOW.parents[2]), TAG="2026.1.1")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual("/dispatches" in self.calls.read_text(), file.endswith("oauth.yml"))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "output"
        self.calls = self.root / "calls"
        gh = self.root / "gh"
        gh.write_text("""#!/bin/sh
echo "$*" >> "$CALLS"
case "$*" in
  "repo list "*) printf 'YunaBraska/Sentrio\\tmain\\nYunaBraska/podlord\\tmain\\n' ;;
  *contents/.github/workflows/release.yml*|*contents/.github/workflows/other.yml*) echo '# yuna-release: true' ;;
  *contents/.github/workflows?ref=main*) printf '.github/workflows/release.yml\\n%s\\n' "$EXTRA" ;;
  *weekly-releases.yml/runs*) echo 11 ;;
  *actions/runs/11/jobs*) printf '%s\\n' "$PRIOR" ;;
  "release list --repo YunaBraska/podlord "*) printf '%s\\n' "$TAG" ;;
  *actions/workflows/release.yml/dispatches*) echo 42 ;;
  *actions/runs/42*) echo completed ;;
  "workflow run update.yml --repo YunaBraska/homebrew-tap --ref main -f dry_run=false") exit 0 ;;
  *) exit 2 ;;
esac
""")
        gh.chmod(0o700)

    def step(self, name, **env):
        code = subprocess.check_output(["ruby", "-ryaml", "-e",
            'steps = YAML.load_file(ARGV[0])["jobs"].values.flat_map { |job| job.fetch("steps", []) }; '
            'print steps.find { |step| step["id"] == ARGV[1] }.fetch("run")', WORKFLOW, name], text=True)
        return subprocess.run(["sh", "-eu", "-c", code], cwd=self.root, capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}", "CALLS": str(self.calls),
                                   "GITHUB_OUTPUT": str(self.out), "RUNNER_TEMP": str(self.root),
                                   "GITHUB_REPOSITORY": "YunaBraska/YunaBraska", "GITHUB_REPOSITORY_OWNER": "YunaBraska",
                                   "GITHUB_EVENT_NAME": "schedule",
                                   "GH_TOKEN": "fixture", "GITHUB_RUN_ID": "99", **env})

    def test_only_first_scheduled_dispatch_runs_and_manual_preview_still_works(self):
        for event, previous, decision in [("schedule", "false", "true"), ("schedule", "true", "false"),
                                          ("workflow_dispatch", "true", "true")]:
            result = self.step("due", GITHUB_EVENT_NAME=event, PRIOR=previous)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.out.read_text().splitlines()[-1], "dispatch=" + decision)

    def test_only_newly_published_versions_notify_the_tap(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / "Casks").mkdir()
        (self.root / "Casks/podlord.rb").write_text("  # yuna-release: YunaBraska/podlord\n")
        subprocess.run(["git", "add", "Casks"], cwd=self.root, check=True)
        for tag, count in [("2026.12.8", 0), ("2026.12.15", 1)]:
            result = self.step("notify", TAG=tag, RUNS=json.dumps([["YunaBraska/podlord", "2026.12.8", 42],
                                                                   ["YunaBraska/other", "none", 43]]))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.calls.read_text().count("workflow run"), count)

    def test_preview_never_dispatches_and_real_batch_records_the_run_id(self):
        (self.root / "releases.tsv").write_text("YunaBraska/podlord\tmain\t.github/workflows/release.yml\n")
        for dry, runs in [("true", []), ("false", [["YunaBraska/podlord", "none", 42]])]:
            result = self.step("dispatch", GITHUB_EVENT_NAME="workflow_dispatch", DRY_RUN=dry, TAG="")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.calls.read_text().count("/dispatches"), len(runs))
            self.assertEqual(json.loads(self.out.read_text().splitlines()[-1].removeprefix("runs=")), runs)

    def test_incomplete_or_ambiguous_workflow_list_does_not_select_a_release(self):
        for extra in ("other.yml", "unreadable.yml"):
            result = self.step("discover", EXTRA=".github/workflows/" + extra)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((self.root / "releases.tsv").read_text(), "")

    def test_exact_product_or_no_dispatch_on_typo(self):
        for requested, count in [("podlord", 1), ("podlorrd", 0), ("*", 2), ("", 0)]:
            result = self.step("discover", GITHUB_EVENT_NAME="workflow_dispatch", TARGET=requested)
            self.assertEqual(result.returncode == 0, count > 0, result.stderr)
            rows = (self.root / "releases.tsv").read_text().splitlines()
            self.assertEqual(len(rows), count)
            if count == 1:
                self.assertEqual(rows[0].split("\t")[0], "YunaBraska/podlord")
