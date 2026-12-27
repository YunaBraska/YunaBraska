"""Exercise the actual scheduled guard and release handoff using the GitHub CLI boundary."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

WORKFLOW = Path(__file__).resolve().parents[3] / "workflows/weekly-releases.yml"


class WeeklyRelease(unittest.TestCase):
    def test_matrix_checks_each_repository_once_and_keeps_failures_independent(self):
        for size in (1, 3, 5, 42):
            rows = [[f"YunaBraska/app-{i}", "main"] for i in range(size)]
            result = self.step("discover", REPOS=json.dumps(rows))
            self.assertEqual(result.returncode, 0, result.stderr)
            batches = json.loads(self.out.read_text().split("batches=")[-1])
            self.assertEqual(len(batches), min(4, size))
            self.assertCountEqual([row for batch in batches for row in batch["repos"]], rows)
        self.assertIn("fail-fast: false", WORKFLOW.read_text())

    def test_distribution_never_waits_for_a_release(self):
        self.assertNotIn("sleep 60", WORKFLOW.read_text())
        self.assertNotIn("timeout-minutes: 240", WORKFLOW.read_text())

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
        self.source(repo)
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
            result = self.step("dispatch", TAG="2026.1.1")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual("/dispatches" in self.calls.read_text(), file.endswith("oauth.yml"))

    def test_bad_repo_does_not_block_others_and_preview_cannot_publish(self):
        repo = self.root / "source"
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                           cwd=repo, check=True)
        self.source(repo)
        git("init", "-q", "--initial-branch=main")
        git("config", "uploadpack.allowFilter", "true")
        for name in ("podlord", "invalid"):
            (self.root / (name + ".git")).symlink_to(repo)
        git("config", "--file", str(self.root / "config"), f"url.{self.root.as_uri()}/.insteadOf", "https://github.com/YunaBraska/")
        git("add", ".")
        git("commit", "-qm", "base")
        preview = self.step("dispatch", GITHUB_EVENT_NAME="workflow_dispatch", DRY_RUN="true")
        self.assertEqual(0, preview.returncode, preview.stderr)
        self.assertNotIn("/dispatches", self.calls.read_text())
        self.assertFalse((self.temp / "windows.jsonl").exists())
        result = self.step("dispatch", REPOS=json.dumps([["YunaBraska/invalid", "main"], ["YunaBraska/podlord", "main"]]))
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(self.calls.read_text().count("/dispatches"), 1)
        self.assertEqual(json.loads((self.temp / "windows.jsonl").read_text()),
                         {"repo": "YunaBraska/podlord", "previous": "", "id": 42})
        (repo / ".github/workflows/other.yaml").write_text("# yuna-release: true\n")
        git("add", ".")
        git("commit", "-qm", "ambiguous release")
        self.assertNotEqual(0, self.step("dispatch").returncode)
        self.assertNotIn("/dispatches", self.calls.read_text())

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
  "repo list "*) echo "$REPOS" | jq 'map({nameWithOwner:.[0],defaultBranchRef:{name:.[1]},isArchived:false,isFork:false})' ;;
  "run list -w weekly-releases.yml "*) echo 99 ;;
  *runs/99/artifacts*) echo 1 ;;
  "run download 99 "*) mkdir -p 99/windows-0; cp windows.jsonl 99/windows-0/ ;;
  "run list -w store-submission.yml "*) echo "$SUBMITTED" ;;
  *weekly-releases.yml/runs*) echo 11 ;;
  *podlord/releases/latest*) echo "$VERSION" ;;
  *docs/Page/_config.yml*) echo "microsoft_store_url: https://apps.microsoft.com/detail/1234567890AB" ;;
  *contents/.github/workflows/windows-store.yml*) echo "identity: Example.Pod" ;;
  *actions/workflows/release.yml/runs*) echo '[42,43]' ;;
  *actions/artifacts?name=*) echo '{"artifacts":[{"id":7,"expired":false,"workflow_run":{"id":42,"head_sha":"abc"}}]}' ;;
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
      {name: "Windows / Package and start installed MSIX", conclusion: $msix}]}' ;;
  *actions/runs/42) echo "$INFO" ;;
  *commits/*) echo "$COMMIT" ;;
  "workflow run store-submission.yml "*"-f product=podlord "*) exit 0 ;;
  *) exit 2 ;;
esac
""")
        gh.chmod(0o700)

    def source(self, repo):
        folder = repo / ".github/workflows"
        folder.mkdir(parents=True)
        (folder / "release.yml").write_text("# yuna-release: true\n")
        (folder / "windows-store.yml").touch()

    def step(self, name, workflow=None, **env):
        workflow = workflow or (WORKFLOW if name in {"due", "discover", "dispatch"} else WORKFLOW.with_name("weekly-distribution.yml"))
        code = subprocess.check_output(["ruby", "-ryaml", "-e",
            'steps = YAML.load_file(ARGV[0])["jobs"].values.flat_map { |job| job.fetch("steps", []) }; '
            'print steps.find { |step| step["id"] == ARGV[1] }.fetch("run")', workflow, name], text=True)
        self.temp = Path(tempfile.mkdtemp(dir=self.root))
        self.calls.write_text("")
        return subprocess.run(["bash", "-eu", "-c", code], cwd=self.root, capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}", "CALLS": str(self.calls),
                                   "GITHUB_WORKSPACE": str(WORKFLOW.parents[2]), "GITHUB_OUTPUT": str(self.out), "RUNNER_TEMP": str(self.temp) if name == "dispatch" else str(self.root),
                                   "REPOS": json.dumps([["YunaBraska/podlord","main"]]), "TARGET": "*",
                                   "GIT_ALLOW_PROTOCOL": "file", "GIT_CONFIG_GLOBAL": str(self.root / "config"),
                                   "GITHUB_REPOSITORY": "YunaBraska/YunaBraska", "GITHUB_REPOSITORY_OWNER": "YunaBraska",
                                   "GITHUB_EVENT_NAME": "schedule",
                                   "GH_TOKEN": "fixture", "GH_REPO": "YunaBraska/YunaBraska",
                                   "GITHUB_RUN_ID": "99", "GITHUB_RUN_ATTEMPT": "1", **env},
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
        runs = json.dumps([{"repo": "YunaBraska/Example"}])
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

    def test_exact_product_or_no_dispatch_on_typo(self):
        for requested, count in [("podlord", 1), ("podlorrd", 0), ("*", 2), ("", 0)]:
            result = self.step("discover", GITHUB_EVENT_NAME="workflow_dispatch", TARGET=requested,
                               REPOS=json.dumps([["YunaBraska/Sentrio", "main"], ["YunaBraska/podlord", "main"]]))
            self.assertEqual(result.returncode == 0, count > 0, result.stderr)
            if count:
                self.assertEqual(len(json.loads(self.out.read_text().split("batches=")[-1])), count)

    def test_fresh_monday_receipts_become_independent_store_jobs(self):
        result = self.step("lookup")
        self.assertNotEqual(result.returncode, 0)
        (self.root / "windows.jsonl").write_text('{"repo":"YunaBraska/podlord","previous":"2026.1.1","id":42}\n')
        result = self.step("lookup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.out.read_text().removeprefix("runs=")),
                         [{"repo": "YunaBraska/podlord", "previous": "2026.1.1", "id": 42}])

    def test_store_does_not_substitute_another_build_of_the_same_commit(self):
        for expected in ("43", "42", ""):
            result = self.step("lookup", WORKFLOW.with_name("store-submission.yml"), COMMIT="abc",
                               PRODUCT="podlord", PLATFORM="WINDOWS", VERSION="2026.12.15", SOURCE_RUN=expected)
            self.assertEqual(result.returncode == 0, expected != "43", result.stderr)
            if expected == "43":
                self.assertFalse(self.out.exists())
            else:
                self.assertIn("run=42", self.out.read_text())

    def test_store_requires_the_original_successful_jobs_and_does_not_repeat(self):
        run = dict(event="workflow_dispatch", head_branch="main", run_attempt=1, head_sha="abc", conclusion="success")
        env = dict(REPO="YunaBraska/podlord", PREVIOUS="2026.12.8", ID="42", TAG="2026.12.15", COMMIT="abc")
        for overrides, changes, status in [
            ({}, {}, "submit"), ({}, {"conclusion": "failure"}, "submit"),
            ({"MSIX": "failure"}, {}, "error"), ({"MSIX": "skipped"}, {}, "error"),
            ({"PUBLISHED": "skipped"}, {}, "error"), ({"COMMIT": "wrong"}, {}, "error"),
            ({"JOB": "delivery / verify / Linux · release"}, {}, "error"),
            ({"TAG": "2026.12.8"}, {}, "skip"), ({}, {"run_attempt": 2}, "error"),
            ({}, {"conclusion": None}, "skip"), ({}, {"conclusion": "cancelled"}, "skip"),
            ({"SUBMITTED": "🚀 Submit · podlord · WINDOWS · 2026.12.15"}, {}, "skip")
        ]:
            with self.subTest(overrides=overrides, changes=changes):
                result = self.step("notify", INFO=json.dumps(run | changes), **(env | overrides))
                self.assertEqual(result.returncode == 0, status != "error", result.stderr)
                calls = self.calls.read_text()
                self.assertEqual(calls.count("workflow run store-submission.yml"), int(status == "submit"))
                if status == "submit":
                    self.assertIn("-f product=podlord -f platform=WINDOWS -f version=2026.12.15 -f submit=true -f source_run=42", calls)
