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

    def test_weekly_compares_product_inputs_even_without_a_pages_workflow(self):
        repo = self.root / "source"
        repo.mkdir()
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                           cwd=repo, check=True)
        git("init", "-q", "--initial-branch=main")
        git("config", "uploadpack.allowFilter", "true")
        git("config", "--file", str(self.root / "config"), f"url.{repo.as_uri()}.insteadOf", "https://github.com/YunaBraska/podlord.git")
        (self.root / "releases.tsv").write_text("YunaBraska/podlord\tmain\t.github/workflows/release.yml\twindows\n")
        for file in ("README.md", "scripts/format.sh", "src/test/java/T.java", "gradle/wrapper/gradle-wrapper.jar",
                     "docs/Page/index.md", "docs/Page/_data/oauth.yml"):
            path = repo / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            git("add", ".")
            git("commit", "-qm", file)
            if file == "README.md":
                git("tag", "2026.1.1")
                continue
            result = self.step("dispatch", GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=str(self.root / "config"),
                               TAG="2026.1.1")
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
  "api repos/YunaBraska/Example/releases/latest") echo "$RELEASE" ;;
  "pr list "*) echo 17 ;;
  "pr view 17 --json state --jq .state") echo MERGED ;;
  "pr view 17 "*)
    jq -n --arg base "$(git rev-parse origin/main)" --arg head "${OVERRIDE:-$(git rev-parse origin/bot/scoop-$(git write-tree))}" \
      --arg result "$RESULT" '{baseRefOid:$base,headRefOid:$head,isCrossRepository:false,state:"OPEN",
      isDraft:false,mergeStateStatus:"CLEAN",statusCheckRollup:[{workflowName:"Validate Scoop packages",
      name:"Install and remove both apps",status:"COMPLETED",conclusion:$result}]}' ;;
  "pr merge 17 --squash --match-head-commit "*) exit 0 ;;
  *actions/runs/11/jobs*)
    jq -n --arg name "$PRIOR" '{jobs:[{steps:[{name:$name,conclusion:"success",started_at:"today"}]}]}' | jq -r "$4" ;;
  "release list --repo YunaBraska/invalid "*) echo HEAD ;;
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
                                   "GITHUB_WORKSPACE": str(WORKFLOW.parents[2]), "GITHUB_OUTPUT": str(self.out), "RUNNER_TEMP": str(self.root),
                                   "GITHUB_REPOSITORY": "YunaBraska/YunaBraska", "GITHUB_REPOSITORY_OWNER": "YunaBraska",
                                   "GITHUB_EVENT_NAME": "schedule",
                                   "GH_TOKEN": "fixture", "GITHUB_RUN_ID": "99", "GITHUB_RUN_ATTEMPT": "1", **env},
                              timeout=10)

    def test_only_first_scheduled_dispatch_runs_and_manual_preview_still_works(self):
        for event, previous, decision in [("schedule", "Discover", "true"), ("schedule", "Dispatch releases", "false"),
                                          ("schedule", "🚀 Dispatch releases", "false"),
                                          ("workflow_dispatch", "🚀 Dispatch releases", "true")]:
            result = self.step("due", GITHUB_EVENT_NAME=event, PRIOR=previous)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.out.read_text().splitlines()[-1], "dispatch=" + decision)

    def test_scoop_updates_only_the_pinned_archive_from_the_official_release(self):
        source = "https://github.com/YunaBraska/Example"
        template = source + "/releases/download/$version/demo.zip"
        manifest = self.root / "bucket/example.json"
        manifest.parent.mkdir()
        old = {"version": "2026.1.1", "checkver": {"github": source},
               "autoupdate": {"architecture": {"64bit": {"url": template}}},
               "architecture": {"64bit": {"url": template.replace("$version", "2026.1.1"), "hash": "a" * 64}}}
        manifest.write_text(json.dumps(old))
        release = {"tag_name": "2026.1.2", "author": {"login": "nanonative-release-publisher[bot]"},
                   "assets": [{"browser_download_url": template.replace("$version", "2026.1.2"),
                               "digest": "sha256:" + "b" * 64, "state": "uploaded"}]}
        runs = json.dumps([["YunaBraska/Example", "2026.1.1", 42, "windows"]])
        self.assertEqual(self.step("scoop", RUNS="[]").returncode, 0)
        self.assertEqual(json.loads(manifest.read_text()), old)
        for invalid in [{"assets": []}, {"author": {"login": "other"}}, {"tag_name": "2025.9.9"}]:
            self.assertNotEqual(self.step("scoop", RUNS=runs, RELEASE=json.dumps(release | invalid)).returncode, 0)
            self.assertEqual(json.loads(manifest.read_text()), old)
        for _ in range(2):
            result = self.step("scoop", RUNS=runs, RELEASE=json.dumps(release))
            self.assertEqual(result.returncode, 0, result.stderr)
            actual = json.loads(manifest.read_text())
            self.assertEqual(actual["version"], "2026.1.2")
            self.assertEqual(actual["architecture"]["64bit"], {"url": template.replace("$version", "2026.1.2"), "hash": "b" * 64})

    def test_scoop_merges_only_the_exact_successfully_installed_commit(self):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                            *args], cwd=self.root, text=True).strip()
        git("init", "-q", "--initial-branch=main")
        git("init", "-q", "--bare", "remote.git")
        git("remote", "add", "origin", (self.root / "remote.git").as_uri())
        manifest = self.root / "bucket/example.json"
        manifest.parent.mkdir()
        manifest.write_text("{}")
        git("add", "bucket")
        git("commit", "-qm", "base")
        git("push", "-q", "origin", "main")
        for result, override in [("FAILURE", ""), ("SUCCESS", "different"), ("SUCCESS", "")]:
            git("switch", "-q", "--detach", "origin/main")
            git("restore", "--staged", "--", "bucket")
            manifest.write_text('{"version":"2026.1.2"}')
            attempt = self.step("submit_scoop", GIT_ALLOW_PROTOCOL="file", RESULT=result, OVERRIDE=override)
            if result == "FAILURE" or override:
                self.assertNotEqual(attempt.returncode, 0)
                self.assertNotIn("pr merge", self.calls.read_text())
            else:
                self.assertEqual(attempt.returncode, 0, attempt.stderr)
                self.assertIn("pr merge 17 --squash --match-head-commit " + git("rev-parse", "FETCH_HEAD"), self.calls.read_text())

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

    def test_bad_release_baseline_blocks_only_that_product(self):
        (self.root / "releases.tsv").write_text("YunaBraska/invalid\tmain\t.github/workflows/release.yml\tapp\n"
                                                "YunaBraska/podlord\tmain\t.github/workflows/release.yml\twindows\n")
        result = self.step("dispatch", TAG="")
        self.assertNotEqual(0, result.returncode)
        self.assertNotIn("invalid/actions/workflows", self.calls.read_text())
        self.assertIn("podlord/actions/workflows", self.calls.read_text())
        self.assertEqual(json.loads(self.out.read_text().strip().removeprefix("runs=")),
                         [["YunaBraska/podlord", "none", 42, "windows"]])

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
