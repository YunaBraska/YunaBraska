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
        (self.root / "releases.tsv").write_text("YunaBraska/podlord\tmain\t.github/workflows/release.yml\twindows\n")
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
  *contents/.github/workflows/distribution.yml*|*contents/.github/workflows/windows-store.yml*) echo 'name: distribution' ;;
  *weekly-releases.yml/runs*) echo 11 ;;
  *actions/runs/11/jobs*) printf '%s\\n' "$PRIOR" ;;
  "release list --repo YunaBraska/"*) printf '%s\\n' "$TAG" ;;
  *actions/workflows/release.yml/dispatches*) echo 42 ;;
  *actions/runs/42/jobs*)
    jq -n --arg name "${JOB:-delivery / delivery / release}" --arg conclusion "${PUBLISHED:-success}" \
      --arg msix "${MSIX:-success}" '{jobs: [{name: $name, conclusion: $conclusion},
      {name: "Windows / Package and start installed MSIX", conclusion: $msix}]}' | jq -r "$4" ;;
  *actions/runs/42*)
    if [ "$WAIT" = yes ] && [ ! -f waited ]; then touch waited; echo pending:abc
    else echo "${STATE:-success}:abc"; fi ;;
  *commits/*) echo "${COMMIT:-abc}" ;;
  "workflow run store-submission.yml "*"-f product=podlord "*) exit "${STORE_EXIT:-0}" ;;
  "workflow run store-submission.yml "*"-f product=SquadSpeak "*) exit 0 ;;
  "workflow run update.yml --repo YunaBraska/homebrew-tap --ref main -f dry_run=false") exit 0 ;;
  *) exit 2 ;;
esac
""")
        gh.chmod(0o700)
        sleep = self.root / "sleep"
        sleep.write_text("#!/bin/sh\ntest -f waited && test ! -f slept && touch slept\n")
        sleep.chmod(0o700)

    def step(self, name, **env):
        code = subprocess.check_output(["ruby", "-ryaml", "-e",
            'steps = YAML.load_file(ARGV[0])["jobs"].values.flat_map { |job| job.fetch("steps", []) }; '
            'print steps.find { |step| step["id"] == ARGV[1] }.fetch("run")', WORKFLOW, name], text=True)
        return subprocess.run(["sh", "-eu", "-c", code], cwd=self.root, capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}", "CALLS": str(self.calls),
                                   "GITHUB_OUTPUT": str(self.out), "RUNNER_TEMP": str(self.root),
                                   "GITHUB_REPOSITORY": "YunaBraska/YunaBraska", "GITHUB_REPOSITORY_OWNER": "YunaBraska",
                                   "GITHUB_EVENT_NAME": "schedule",
                                   "GH_TOKEN": "fixture", "GITHUB_RUN_ID": "99", "GITHUB_RUN_ATTEMPT": "1", **env},
                              timeout=10)

    def test_only_first_scheduled_dispatch_runs_and_manual_preview_still_works(self):
        for event, previous, decision in [("schedule", "false", "true"), ("schedule", "true", "false"),
                                          ("workflow_dispatch", "true", "true")]:
            result = self.step("due", GITHUB_EVENT_NAME=event, PRIOR=previous)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.out.read_text().splitlines()[-1], "dispatch=" + decision)

    def tap(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / "Casks").mkdir()
        (self.root / "Casks/podlord.rb").write_text("  # yuna-release: YunaBraska/podlord\n")
        subprocess.run(["git", "add", "Casks"], cwd=self.root, check=True)

    def test_only_newly_published_versions_notify_the_tap(self):
        self.tap()
        for tag, count in [("2026.12.8", 0), ("2026.12.15", 1)]:
            result = self.step("notify", GITHUB_EVENT_NAME="workflow_dispatch", TAG=tag,
                               RUNS=json.dumps([["YunaBraska/podlord", "2026.12.8", 42, "windows"],
                                                ["YunaBraska/other", "none", 43, "other"]]))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.calls.read_text().count("workflow run"), count)

    def test_failed_first_app_release_without_tap_is_visible_and_other_apps_continue(self):
        self.tap()
        result = self.step("notify", WAIT="yes", STATE="failure", TAG="none",
                           RUNS=json.dumps([["YunaBraska/Viamiora", "none", 42, "app"],
                                            ["YunaBraska/podlord", "none", 42, "windows"]]))
        self.assertNotEqual(result.returncode, 0)
        for app in ("Viamiora", "podlord"):
            self.assertIn(f"https://github.com/YunaBraska/{app}/actions/runs/42", result.stdout)
        self.assertNotIn("workflow run", self.calls.read_text())

    def test_discovery_carries_app_capabilities_to_the_release_watch(self):
        for extra, kind in [("", "other"), ("distribution", "app"), ("windows-store", "windows")]:
            path = f".github/workflows/{extra}.yml" if extra else ""
            result = self.step("discover", EXTRA=path, GITHUB_EVENT_NAME="workflow_dispatch", TARGET="podlord")
            self.assertEqual(result.returncode, 0, result.stderr)
            result = self.step("dispatch", TAG="")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(self.out.read_text().splitlines()[-1].removeprefix("runs=")),
                             [["YunaBraska/podlord", "none", 42, kind]])

    def test_monday_notifies_tap_immediately_and_store_once_after_success(self):
        self.tap()
        result = self.step("notify", WAIT="yes", TAG="2026.12.15",
                           RUNS=json.dumps([["YunaBraska/podlord", "2026.12.8", 42, "windows"]]))
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertEqual(calls.count("workflow run update.yml"), 1)
        self.assertEqual(calls.count("workflow run store-submission.yml"), 1)
        self.assertLess(calls.index("workflow run update.yml"), calls.rindex("actions/runs/42"))
        self.assertIn("-f product=podlord -f platform=WINDOWS -f version=2026.12.15 -f submit=true", calls)

    def test_store_does_not_depend_on_a_tap_entry(self):
        self.tap()
        result = self.step("notify", TAG="2026.12.15",
                           RUNS=json.dumps([["YunaBraska/SquadSpeak", "2026.12.8", 42, "windows"]]))
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertIn("-f product=SquadSpeak -f platform=WINDOWS", calls)
        self.assertNotIn("workflow run update.yml", calls)

    def test_missing_tap_reports_failure_without_blocking_a_store_release(self):
        result = self.step("notify", TAG="2026.12.15",
                           RUNS=json.dumps([["YunaBraska/SquadSpeak", "2026.12.8", 42, "windows"]]))
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.calls.exists())
        self.assertIn("-f product=SquadSpeak -f platform=WINDOWS", self.calls.read_text())

    def test_failed_dispatch_reports_failure_without_dropping_other_updates(self):
        self.tap()
        result = self.step("notify", STORE_EXIT="1", TAG="2026.12.15",
                           RUNS=json.dumps([["YunaBraska/podlord", "2026.12.8", 42, "windows"],
                                            ["YunaBraska/SquadSpeak", "2026.12.8", 42, "windows"]]))
        self.assertNotEqual(result.returncode, 0)
        calls = self.calls.read_text()
        self.assertEqual(calls.count("workflow run store-submission.yml"), 2)
        self.assertEqual(calls.count("workflow run update.yml"), 1)

    def test_an_unrelated_failed_channel_does_not_block_a_verified_msix(self):
        self.tap()
        result = self.step("notify", STATE="failure", TAG="2026.12.15",
                           RUNS=json.dumps([["YunaBraska/podlord", "2026.12.8", 42, "windows"]]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text().count("workflow run store-submission.yml"), 1)

    def test_store_skips_failed_unpublished_unrelated_unchanged_and_replayed_runs(self):
        self.tap()
        for overrides in [{"MSIX": "failure"}, {"MSIX": "skipped"}, {"STATE": "cancelled"}, {"PUBLISHED": "skipped"},
                          {"JOB": "delivery / verify / Linux · release"}, {"GITHUB_EVENT_NAME": "workflow_dispatch"},
                          {"TAG": "2026.12.8"}, {"GITHUB_RUN_ATTEMPT": "2"}, {"COMMIT": "another"}]:
            with self.subTest(overrides=overrides):
                result = self.step("notify", RUNS=json.dumps([["YunaBraska/podlord", "2026.12.8", 42, "windows"]]),
                                   **{"TAG": "2026.12.15", **overrides})
                self.assertNotIn("store-submission.yml", self.calls.read_text())
                self.assertEqual(result.returncode == 0, not overrides.keys() & {"COMMIT", "MSIX", "PUBLISHED", "JOB"}, result.stderr)

    def test_preview_never_dispatches_and_real_batch_records_the_run_id(self):
        (self.root / "releases.tsv").write_text("YunaBraska/podlord\tmain\t.github/workflows/release.yml\twindows\n")
        for dry, runs in [("true", []), ("false", [["YunaBraska/podlord", "none", 42, "windows"]])]:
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
