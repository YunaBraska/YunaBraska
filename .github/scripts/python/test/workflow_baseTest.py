import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "reconcile-workflow-base.py"


def maintenance_step(marker):
    workflow = SCRIPT.parents[1] / "workflows/weekly-maintenance.yml"
    select = ('steps = YAML.load_file(ARGV[0])["jobs"]["maintenance"]["steps"]; '
              'print steps.find { |step| step["run"].to_s.include?(ARGV[1]) }.fetch("run")')
    return subprocess.check_output(["ruby", "-ryaml", "-e", select, workflow, marker], text=True)


class WorkflowBaseTest(unittest.TestCase):
    def setUp(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.repo = Path(context.name)
        self.git("init", "-qb", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.path = self.repo / ".github/workflows/build.yml"
        self.path.parent.mkdir(parents=True)
        self.commit("a", "old")
        self.git("switch", "-qc", "maintenance")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True, stderr=subprocess.PIPE).strip()

    def commit(self, pin, mode):
        self.path.write_text("    uses: YunaBraska/YunaBraska/.github/workflows/wc_test.yml@" + pin*40 +
                             "\n    with:\n      mode: " + mode + "\n"
                             "    - uses: YunaBraska/YunaBraska/.github/actions/apple-signing/installer@" + pin*40 + "\n")
        self.git("add", ".")
        self.git("commit", "-qm", mode)

    def reconcile(self):
        return subprocess.run([sys.executable, SCRIPT, "main"], cwd=self.repo, capture_output=True)

    def test_effective_protection_requires_the_single_actions_gate(self):
        step = maintenance_step("only_ci_required()")
        verify = step[step.index("only_ci_required()"):step.index("sync_shared_workflow_refs()")]
        for rules, classic, valid in [
            (["CI"], [], True), ([], ["CI"], True), ([], [], False),
            (["CI"], ["build / build"], False), (["CI", "build / macos"], [], False),
        ]:
            with self.subTest(rules=rules, classic=classic):
                def checks(names):
                    return [{"context": name, "app_id": 15368} for name in names]
                effective = [{"type": "required_status_checks", "parameters": {
                    "strict_required_status_checks_policy": True,
                    "required_status_checks": [{"context": name, "integration_id": 15368} for name in rules]}}]
                branch = {"protection": {"required_status_checks": {"checks": checks(classic)}}}
                check = subprocess.run(["sh", "-ec", verify + "only_ci_required"],
                                       input=json.dumps([effective, branch]), text=True, capture_output=True)
                self.assertEqual(check.returncode == 0, valid, check.stderr)

    def test_unprotected_app_never_reaches_push_or_merge_even_with_an_open_pin_pr(self):
        self.git("switch", "-q", "main")
        self.path.with_name("build-pr.yml").write_text("uses: YunaBraska/YunaBraska/.github/actions/app-check@" + "a"*40)
        self.git("add", ".")
        self.git("commit", "-qm", "require CI on main only")
        step = maintenance_step("merge_ready_prs()")
        external = r"""
gh() {
  case "$*" in
    'api repos/org/central/commits/main '*) echo "$GITHUB_SHA" ;;
    'api --silent repos/org/app/actions/workflows/build-pr.yml') ;;
    'repo list '*) printf 'org/app\tmain\n' ;;
    'pr list '*isDraft*) echo 'unexpected merge phase' >&2; exit 99 ;;
    'pr list '*) printf '%b' "$OPEN" ;;
    'api repos/org/app/rules/branches/main') echo '[]' ;;
    'api repos/org/app/branches/main') echo '{"protection":{"required_status_checks":{"checks":[]}}}' ;;
    *) echo "unexpected $*" >&2; exit 99 ;;
  esac
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            for opened in ["", "8\tmaintenance\n"]:
                env = dict(PATH=os.environ["PATH"], GH_TOKEN="test", GITHUB_REPOSITORY="org/central",
                           GITHUB_REPOSITORY_OWNER="org", GITHUB_SHA="b"*40, GITHUB_REF_NAME="main",
                           RUNNER_TEMP=tmp, GITHUB_RUN_ID="1", OPEN=opened, GIT_ALLOW_PROTOCOL="file",
                           GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{self.repo.as_uri()}.insteadOf",
                           GIT_CONFIG_VALUE_0="https://github.com/org/app.git", GITHUB_WORKSPACE=str(SCRIPT.parents[2]),
                           dry_run="false", workflow_refs_only="false", APP_VERSIONS="")
                result = subprocess.run(["sh", "-ec", external + step[step.index("repositories_file="):]],
                                        cwd=SCRIPT.parents[2], env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("org/app has inconsistent branch protection", result.stdout)
                self.assertNotIn("unexpected", result.stderr)

    def test_xcode_dry_run_upgrades_only_shared_apple_jobs_without_publishing(self):
        workflows = self.path.parent
        shutil.copytree(SCRIPT.parents[1] / "workflows", workflows, dirs_exist_ok=True)
        (self.repo / ".github/scripts").mkdir()
        shutil.copy(SCRIPT.with_name("app-dependencies.py"), self.repo / ".github/scripts")
        old = (workflows / "test-ios-app-store.yml").read_text().split("runs-on: xcode-")[1].splitlines()[0]
        self.path.write_text(f"jobs:\n  other:\n    runs-on: xcode-{old}\n")
        self.git("add", ".")
        self.git("commit", "-qm", "existing runners")
        head = self.git("rev-parse", "HEAD")
        step = maintenance_step("gh pr create --draft")
        new = str(int(old) + 1)
        expected = {}
        for path in workflows.glob("*.yml"):
            data = path.read_text()
            if ".github/actions/apple-toolchain" in data:
                self.assertIn(f"xcode-{old}", data, path)
                data = data.replace(f"xcode-{old}", f"xcode-{new}")
            expected[path] = data
        for major, change in [(new, True), (new, False), (old, False)]:
            env = dict(PATH=os.environ["PATH"], DRY_RUN="true", GITHUB_REPOSITORY="YunaBraska/YunaBraska",
                       APP_VERSIONS=json.dumps({"xcode": {"version": major}}))
            diff = subprocess.check_output(["sh", "-ec", step], cwd=self.repo, env=env, text=True)
            self.assertEqual(self.git("rev-parse", "HEAD"), head)
            for path, data in expected.items():
                self.assertEqual(path.read_text(), data, path)
            self.assertEqual(f"+    runs-on: xcode-{new}" in diff, change)

    def test_pins_conflict_keeps_latest_caller_settings_without_rewriting_history(self):
        self.commit("b", "old")
        old = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        self.commit("c", "store")
        self.git("switch", "-q", "maintenance")
        self.assertEqual(self.reconcile().returncode, 0)
        self.assertEqual(self.git("diff", "main"), "")
        self.git("merge-base", "--is-ancestor", old, "HEAD")
        tip = self.git("rev-parse", "HEAD")
        self.assertEqual(self.reconcile().returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), tip)

    def test_conflicting_product_changes_are_not_overwritten(self):
        self.commit("b", "feature")
        old = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        self.commit("c", "store")
        self.git("switch", "-q", "maintenance")
        self.assertNotEqual(self.reconcile().returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), old)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_nonconflicting_product_work_is_preserved(self):
        self.commit("b", "feature")
        self.git("switch", "-q", "main")
        (self.repo / "README.md").write_text("New documentation")
        self.git("add", ".")
        self.git("commit", "-qm", "docs")
        self.git("switch", "-q", "maintenance")
        self.assertEqual(self.reconcile().returncode, 0)
        self.assertIn("mode: feature", self.path.read_text())
        self.assertTrue((self.repo / "README.md").is_file())

    def test_only_used_workflows_and_their_dependencies_refresh_pins(self):
        step = maintenance_step("sync_shared_workflow_refs()")
        update = step[step.index("changed=false"):step.index("# Only the trusted central script")]
        prefix = "YunaBraska/YunaBraska/.github/"
        self.path.write_text("uses: ./.github/workflows/sign.yml\n")
        self.path.with_name("sign.yml").write_text("uses: $/.github/actions/apple-signing/installer\n")
        keychain = self.repo / ".github/actions/apple-signing/keychain.sh"
        keychain.parent.mkdir(parents=True)
        keychain.write_text("v1")

        def refs(revision):
            return (f"  uses: {prefix}workflows/build.yml@{revision} # signed\n" +
                    f"  - uses: {prefix}actions/app-check@{revision}\n"
                    f"  - uses: {prefix}actions/cache/setup@{revision}\n"
                    f"  - uses: {prefix}actions/apple-signing@main\n  - uses: actions/checkout@{'a'*40}\n")

        def revision():
            self.git("add", ".")
            self.git("commit", "-qm", "central")
            return self.git("rev-parse", "HEAD")

        old = revision()
        with tempfile.TemporaryDirectory() as checkout:
            subprocess.run(["git", "init", "-q", checkout], check=True)
            src = Path(checkout) / ".github/workflows/build.yml"
            src.parent.mkdir(parents=True)
            src.write_text(refs(old))
            subprocess.run(["git", "-C", checkout, "add", "."], check=True)
            self.path.with_name("java.yml").write_text("jobs: {}")
            external = Path(checkout) / "external"
            external.write_text(refs(old))
            src.with_name("link.yaml").symlink_to(external)
            for change in (None, keychain):
                if change:
                    change.write_text("v2")
                head = revision()
                env = dict(PATH=os.environ["PATH"], checkout=checkout,
                           GITHUB_WORKSPACE=str(SCRIPT.parents[2]), shared_revision=head)
                changed = subprocess.check_output(["sh", "-ec", update + 'echo "$changed"'], cwd=self.repo, env=env)
                self.assertEqual(changed.strip(), b"true" if change else b"false")
                self.assertEqual(src.read_text(), refs(head if change else old))
                self.assertEqual(external.read_text(), refs(old))


class WeeklyMergeTest(unittest.TestCase):

    def test_workflow_checks_parse_jobs_and_steps_without_executing_them(self):
        for name in ("wc_draft", "wc_java_build_common"):
            workflow = SCRIPT.parents[1] / f"workflows/{name}.yml"
            self.assertIn("uses: $/.github/actions/workflow-syntax", workflow.read_text())
        action = SCRIPT.parents[1] / "actions/workflow-syntax/action.yml"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".github/workflows"
            path.mkdir(parents=True)
            step = json.loads(subprocess.check_output([
                "ruby", "-ryaml", "-rjson", "-e",
                'puts YAML.load_file(ARGV[0]).fetch("runs").fetch("steps").first.to_json', action]))
            script = Path(tmp) / "check.rb"
            script.write_text(step["run"])
            candidate = path / "build.yml"
            for content, valid in [
                ("on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - run: touch executed\n", True),
                ("on: push\njobs:\n  build:\n    uses: ./build.yml\n    with: # missing inputs\n", False),
                ("on: push\njobs:\n  build:\n    steps:\n      - uses: actions/checkout@v7\n        with:\n", False),
                ("on: push\njobs:\n  build:\n    steps:\n      - run: |\n          with:\n", True),
                ("on: push\njobs: [", False),
                ("on: push\njobs: {}\n", False),
                ("jobs:\n  build: {}\n", False),
            ]:
                candidate.write_text(content)
                result = subprocess.run(step["shell"].format(script.name).split(), cwd=tmp, capture_output=True)
                self.assertEqual(result.returncode == 0, valid, result.stderr)
                self.assertFalse((Path(tmp) / "executed").exists())

    def test_maintenance_rejects_an_action_missing_at_the_target_revision(self):
        validator = SCRIPT.with_name("check-workflow-calls.rb")
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            action = Path(tmp) / "actions/apple-signing/sparkle"
            app.mkdir()
            action.mkdir(parents=True)
            (app / "release.yml").write_text("jobs:\n  sign:\n    steps:\n"
                "      - uses: YunaBraska/YunaBraska/.github/actions/apple-signing/sparkle@" + "a"*40 + "\n")
            check = ["ruby", validator, app, Path(tmp) / "workflows", "b"*40]
            result = subprocess.run(check, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("release.yml: sign -> missing actions/apple-signing/sparkle", result.stderr)
            (action / "action.yml").touch()
            subprocess.run(check, check=True)

    def test_release_pin_upgrade_needs_matching_publication_trigger_and_product(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = Path(folder.name)
        shared = app / "shared"
        shared.mkdir()
        (shared / "wc_app_delivery.yml").write_text("on:\n  workflow_call:\n    inputs:\n"
            "      mode: {type: string}\n      bundle_id: {type: string}\n")
        job = "    uses: YunaBraska/YunaBraska/.github/workflows/wc_app_delivery.yml@" + "a"*40
        (app / "release.yml").write_text("jobs:\n  delivery:\n" + job + "\n    with: {mode: release, bundle_id: org.demo}\n")
        check = ["ruby", SCRIPT.with_name("check-workflow-calls.rb"), app, shared, "a"*40]
        self.assertNotEqual(subprocess.run(check, capture_output=True).returncode, 0)
        for event, bundle, ok in [("created", "org.demo", False), ("published", "org.other", False),
                                  ("published", "org.demo", True)]:
            (app / "distribution.yml").write_text("on:\n  release:\n    types: [" + event + "]\njobs:\n  apple:\n" +
                job + "\n    with: {mode: distribution, bundle_id: " + bundle + "}\n")
            self.assertEqual(subprocess.run(check, capture_output=True).returncode == 0, ok)

    def test_candidate_workflow_must_accept_the_actual_app_call(self):
        validator = SCRIPT.with_name("check-workflow-calls.rb")
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app/.github/workflows"
            target = Path(tmp) / "central/.github/workflows"
            app.mkdir(parents=True)
            target.mkdir(parents=True)
            (app / "pr.yml").write_text("jobs:\n  windows:\n    uses: YunaBraska/YunaBraska/.github/workflows/windows.yml@" + "a"*40 +
                                        "\n    with:\n      store_build: true\n")
            def validate(call):
                (target / "windows.yml").write_text("on:\n  workflow_call:\n" + call)
                return subprocess.run(["ruby", validator, str(app), str(target), "b"*40], capture_output=True)
            self.assertNotEqual(validate("").returncode, 0)
            accepts_store = "    inputs:\n      store_build: {type: boolean}\n"
            self.assertEqual(validate(accepts_store).returncode, 0)
            self.assertNotEqual(validate(accepts_store + "    secrets:\n      SIGNING: {required: true}\n").returncode, 0)

    def test_only_a_green_current_head_can_merge_and_missing_checks_use_normal_dispatch(self):
        step = maintenance_step("merge_ready_prs()")
        merge = step[step.index("merge_ready_prs()"):step.index('\nsync_shared_workflow_refs "${GITHUB_SHA}"')]
        fake_gh = """#!/bin/sh
set -eu
case "$1 $2" in
  'pr list') printf '9\\tbot/maintenance-test\\t123abc\\n' ;;
  'run list')
    if [ "$GATE" = app ] && [ "$3 $4" != '--event pull_request' ]; then exit 99; fi
    printf '%s\\n' "$BUILD" ;;
  'pr view')
    while [ "$1" != --jq ]; do shift; done
    printf '%s' "$PR" | jq -r "$2" ;;
  'pr merge'|'workflow run') printf '%s\\n' "$*" >> calls ;;
  *) exit 99 ;;
esac
"""
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp) / "gh"
            gh.write_text(fake_gh)
            gh.chmod(0o755)
            calls = Path(tmp) / "calls"
            approved = "pr merge 9 --repo org/app --squash --match-head-commit 123abc --delete-branch"
            green = dict(headRefOid="123abc", isDraft=False, mergeStateStatus="CLEAN",
                         statusCheckRollup=[{"status": "COMPLETED", "conclusion": "SUCCESS"}])
            for gate, build, change, dry, expected in [
                ("standard", "success", {}, "false", approved),
                ("standard", "missing", {}, "false", "workflow run build-pr.yml --repo org/app --ref bot/maintenance-test"),
                ("app", "success", {}, "false", approved), ("app", "missing", {}, "false", ""),
                ("app", "success", {"headRefOid": "changed"}, "false", ""),
                ("app", "success", {"isDraft": True}, "false", ""),
                ("app", "success", {"mergeStateStatus": "BEHIND"}, "false", ""),
                ("app", "success", {"statusCheckRollup": [{"state": "FAILURE"}]}, "false", ""),
                ("app", "success", {"statusCheckRollup": [{"status": "IN_PROGRESS"}]}, "false", ""),
                ("app", "failure", {}, "false", ""), ("app", "in_progress", {}, "false", ""),
                ("app", "success", {}, "true", ""),
            ]:
                with self.subTest(gate=gate, build=build, change=change, dry=dry):
                    calls.write_text("")
                    subprocess.run(["sh", "-ec", merge + '\nmerge_ready_prs org/app main "$GATE"'], cwd=tmp,
                                   env={**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"],
                                        "GATE": gate, "BUILD": build, "PR": json.dumps(green | change),
                                        "dry_run": dry, "failures": "0"}, capture_output=True, check=True)
                    self.assertEqual(calls.read_text().strip(), expected)
