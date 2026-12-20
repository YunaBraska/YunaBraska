"""Exercise the actual scheduled guard and release handoff using the GitHub CLI boundary."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

WORKFLOW = Path(__file__).resolve().parents[3] / "workflows/weekly-releases.yml"


class WeeklyRelease(unittest.TestCase):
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
                                   "GITHUB_REPOSITORY": "YunaBraska/YunaBraska", "GITHUB_EVENT_NAME": "schedule",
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
