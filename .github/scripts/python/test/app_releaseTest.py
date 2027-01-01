"""Exercise the same date and publication entry point used by app workflows."""
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import subprocess
import textwrap
import sys
import tempfile
import unittest

VERSION = Path(__file__).resolve().parents[3] / "actions/app-version/version.py"


class ChocolateyMetadataTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell required for the Chocolatey check")
    def test_only_a_confirmed_absence_permits_chocolatey_publication(self):
        workflow = (VERSION.parents[2] / "workflows/wc_chocolatey_publish.yml").read_text()
        script = workflow.split("id: existing\n", 1)[1].split("run: |\n", 1)[1].split("\n      - ", 1)[0]
        for code, status, link, expected in [(404, "", "", "false"), (503, "", "", None),
                                             (200, "Approved", "demo", "true"), (200, "Submitted", "demo", "true"),
                                             (200, "Rejected", "demo", None), (200, "Approved", "other", None)]:
            with self.subTest(code=code, status=status, link=link), tempfile.TemporaryDirectory() as root:
                output = Path(root) / "output"
                env = dict(PATH=os.environ["PATH"], GITHUB_REPOSITORY="owner/demo", PACKAGE_ID="demo",
                           PACKAGE_VERSION="2026.1.1", GITHUB_OUTPUT=str(output))
                fixture = f"""function Invoke-WebRequest {{
                    @{{StatusCode={code}; Content='<entry><properties><PackageStatus>{status}</PackageStatus>
                    <ReleaseNotes>https://github.com/owner/{link}/releases/tag/2026.1.1</ReleaseNotes>
                    </properties></entry>'}}
                }}
                """
                result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command",
                                         fixture + textwrap.dedent(script)], env=env, capture_output=True, timeout=15)
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(output.exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(output.read_text().strip(), "skip=" + expected)

    def test_publisher_requests_every_github_field_it_reads(self):
        workflow = (VERSION.parents[2] / "workflows/wc_chocolatey_publish.yml").read_text()
        for variable in ("release", "repo"):
            query = re.search(rf"\${variable} = gh {variable} view .*?--json ([\w,]+)", workflow)
            self.assertIsNotNone(query, variable)
            used = set(re.findall(rf"\${variable}\.(\w+)", workflow))
            self.assertEqual(used - set(query[1].split(",")), set(), variable)


class MicrosoftDeliveryTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell required for the Microsoft Store check")
    def test_only_a_newer_release_reaches_partner_center(self):
        workflow = (VERSION.parents[2] / "workflows/store-submission.yml").read_text()
        script = textwrap.dedent(workflow.split("Submit only an existing product", 1)[1].split("run: |\n", 1)[1])
        service = """
        $ErrorActionPreference = 'Stop'
        function msstore {
          switch ($args -join ' ') {
            'reconfigure --tenantId t --sellerId s --clientId c --clientSecret k' {}
            'apps get demo' { '{"id":"demo","packageIdentityName":"Demo","lastPublishedApplicationSubmission":{"id":"3"}}' }
            'submission get demo' { $env:RESPONSE }
            'publish demo.msix -id demo' { 'submitted' }
            default { throw 'Unexpected Store command' }
          }
        }
        """
        for submission, versions, result in [
            ("3", ["2026.1.1.0"], "submitted"), ("3", ["2026.2.1.42", "2026.1.1.0"], "skip"),
            ("3", ["2026.10.1.0"], "stop"), ("3", [], "stop"), ("3", ["invalid"], "stop"),
            ("4", ["2026.1.1.0"], "stop"),
        ]:
            with self.subTest(submission=submission, versions=versions):
                response = dict(id=submission, applicationPackages=[dict(version=v) for v in versions])
                env = dict(TENANT="t", SELLER="s", CLIENT="c", CLIENT_SECRET="k", PRODUCT_ID="demo", IDENTITY="Demo",
                           PACKAGE="demo.msix", VERSION="2026.2.1", RESPONSE=json.dumps(response))
                run = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", service + script],
                                     env=env, text=True, capture_output=True, timeout=15)
                self.assertEqual(run.returncode == 0, result != "stop", run.stderr)
                self.assertEqual("submitted" in run.stdout.splitlines(), result == "submitted", run.stdout)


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
  list) printf '%s\\n' "$BASE" ;;
  repos/owner/app/releases*) printf '%s\\n' "$RELEASE" ;;
  repos/owner/app/git/matching-refs/tags/*) printf '%s\\n' "$TAG" ;;
  repos/owner/app/actions/workflows/build-pr.yml/runs[?]*) printf '%s\\n' "$RUNS" ;;
  repos/owner/app/actions/runs/42/jobs[?]*) printf '%s\\n' "$JOBS" ;;
  repos/owner/app/actions/runs/42/artifacts[?]*) printf '%s\\n' "$FILES" ;;
  repos/owner/app/git/commits/*) printf '%s\\n' "$MERGE" ;;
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
                   BASE=self.git("tag", "--list", "2024.2.29"), RELEASE="", TAG="", STATUS="0")
        env.update(values)
        result = subprocess.run([sys.executable, VERSION], cwd=self.root, env=env, text=True, capture_output=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("release=true", result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())

    def test_snapshot_requires_current_complete_pull_request_and_identical_sources(self):
        tree = self.git("rev-parse", "HEAD^{tree}")
        head, base, pin = "a" * 40, "b" * 40, "c" * 40
        scope = {"path": "YunaBraska/YunaBraska/.github/workflows/wc_app_changes.yml@" + pin}
        local = {"ref": "refs/pull/12/merge", "sha": "d" * 40, "path": "owner/app/.github/workflows/ci.yml@" + "d" * 40}
        run = dict(id=42, run_attempt=1, head_commit={"tree_id": tree}, head_sha=head, head_repository={"full_name": "owner/app"},
                   path=".github/workflows/build-pr.yml", event="pull_request", conclusion="success", status="completed",
                   created_at=datetime.now(timezone.utc).isoformat(),
                   referenced_workflows=[scope, local, {"path": scope["path"].replace("app_changes", "cpp_macos_build")}])
        merge = dict(tree={"sha": tree}, parents=[{"sha": base}, {"sha": head}])
        gate = dict(name="CI", conclusion="success")
        files = dict(total_count=2, artifacts=[dict(name="release-macos-" + arch, expired=False, size_in_bytes=31)
                                              for arch in ("ARM64", "X64")])
        env = dict(SNAPSHOT_WORKFLOW=pin, GITHUB_EVENT_NAME="push", PARENT_SHA=base, SNAPSHOT_TREE=tree,
                   RUNS=json.dumps(dict(workflow_runs=[run])), JOBS=json.dumps(dict(jobs=[gate])),
                   MERGE=json.dumps(merge), FILES=json.dumps(files), GITHUB_STEP_SUMMARY=str(self.root / "summary"))
        self.assertEqual(self.decide("", **env).get("verified_run"), "42")
        self.assertIn("owner/app/actions/runs/42", (self.root / "summary").read_text())
        swift = dict(run, referenced_workflows=[scope, {"path": scope["path"].replace("app_changes", "swift_build_common")}])
        workspace = dict(total_count=1, artifacts=[dict(name="build-workspace", expired=False, size_in_bytes=31)])
        swift_env = dict(env, RUNS=json.dumps(dict(workflow_runs=[swift])), FILES=json.dumps(workspace))
        self.assertEqual(self.decide("", **swift_env).get("verified_run"), "42")
        workers = [{"path": scope["path"].replace("app_changes", "cpp_" + os_name + "_build")}
                   for os_name in ("windows", "linux")]
        for refs, names in (
            ([scope, local, workers[0]], ["app-native-candidates-" + local["sha"], "release-windows-x86_64"]),
            (run["referenced_workflows"] + workers, ["release-macos-ARM64", "release-macos-X64",
              "release-linux-ARM64", "release-linux-X64", "release-windows-x86_64"]),
        ):
            native = dict(run, referenced_workflows=refs)
            for count in range(len(names) + 1):
                packages = [dict(name=name, expired=False, size_in_bytes=31) for name in names[:count]]
                options = dict(env, RUNS=json.dumps(dict(workflow_runs=[native])),
                               FILES=json.dumps(dict(total_count=count, artifacts=packages)))
                self.assertEqual(bool(self.decide("", **options).get("verified_run")), count == len(names))
        self.assertFalse(self.decide("auto", **env).get("verified_run"))
        for change in (dict(head_repository={"full_name": "fork/app"}), dict(head_commit={"tree_id": head}),
                       dict(path=".github/workflows/other.yml"), dict(conclusion="cancelled"), dict(event="push"), dict(run_attempt=2),
                       dict(created_at="2001-01-01T10:00:00Z"), dict(referenced_workflows=[local])):
            with self.subTest(change=change):
                result = self.decide("", **dict(env, RUNS=json.dumps(dict(workflow_runs=[dict(run, **change)]))))
                self.assertFalse(result.get("verified_run"))
        for change in (dict(STATUS="1"), dict(RUNS="invalid"), dict(GITHUB_EVENT_NAME="workflow_dispatch"),
                       dict(GITHUB_REF="refs/heads/topic"), dict(PARENT_SHA=head), dict(SNAPSHOT_TREE=""),
                       dict(MERGE=json.dumps(dict(merge, tree={"sha": base}))),
                       dict(JOBS=json.dumps(dict(jobs=[dict(gate, conclusion="failure")]))),
                       dict(JOBS=json.dumps(dict(jobs=[dict(gate, name="Draft")]))),
                       dict(FILES=json.dumps(dict(total_count=1, artifacts=files["artifacts"][:1]))),
                       dict(FILES=json.dumps(dict(total_count=1, artifacts=[dict(name="reports", expired=False, size_in_bytes=31)]))),
                       dict(FILES=json.dumps(dict(total_count=0, artifacts=[]))),
                       dict(FILES=json.dumps(dict(files, artifacts=[dict(f, expired=True) for f in files["artifacts"]])))):
            with self.subTest(change=change):
                self.assertFalse(self.decide("", **dict(env, **change)).get("verified_run"))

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

    def test_maintenance_is_not_a_release_even_across_many_commits(self):
        self.git("tag", "2024.2.29")
        for name in ("mvnw", "mvnw.cmd", ".mvn/wrapper/maven-wrapper.properties", "gradlew",
                     "gradlew.bat", "gradle/wrapper/gradle-wrapper.jar", ".swift-version", "rust-toolchain.toml",
                     "Tools/formatter-version", "scripts/check.sh", "scripts/format.sh", "scripts/check_coverage.sh",
                     "scripts/generate-doc-screenshots.sh", "snap/test-installed.sh", "cmake/DiscoverTests.cmake",
                     "IssueLight/ReviewUITests/Login.swift", "app/src/test/java/Unit.java", "doc/manuals/logo.png",
                     "test/example.ts", "src/index.spec.ts", "jest.config.js", "Makefile", "Brewfile"):
            self.change(name)
        self.assertEqual(self.decide()["release"], "false")
        self.change("src/main/resources/templates/README.md")
        self.assertEqual(self.decide()["release"], "true")

    def test_bundled_qt_updates_ship_without_source_changes(self):
        self.git("tag", "2024.2.29")
        self.change("tools/qt-version")
        self.assertEqual(self.decide()["release"], "true")

    def test_release_inputs_behind_a_large_diff_and_a_revert(self):
        self.git("tag", "2024.2.29")
        for i in range(305):
            (self.root / f"README-{i}.md").touch()
        self.change("ui/i18n/sv.ts")
        self.assertEqual(self.decide()["release"], "true")
        self.git("rm", "-q", "ui/i18n/sv.ts")
        self.git("commit", "-qm", "undo shipping change")
        self.assertEqual(self.decide()["release"], "false")

    def test_development_dependencies_do_not_ship_but_runtime_dependencies_do(self):
        for name, manifest in [
                ("pom.xml", '<project><properties><j>TEST</j><lib>PROD</lib></properties><dependencies>'
                 '<dependency><version>${j}</version><scope>test</scope></dependency>'
                 '<dependency><version>${lib}</version></dependency></dependencies></project>'),
                ("package.json", '{"devDependencies":{"jest":"TEST"},"dependencies":{"lib":"PROD"}}'),
                ("package-lock.json", '{"packages":{"":{"devDependencies":{"jest":"TEST"}},'
                 '"node_modules/jest":{"dev":true,"version":"TEST"},"node_modules/lib":{"version":"PROD"}}}')]:
            with self.subTest(name=name):
                for test, prod, release in [("1", "1", None), ("2", "1", "false"), ("2", "2", "true")]:
                    (self.root / name).write_text(manifest.replace("TEST", test).replace("PROD", prod))
                    self.git("add", name)
                    self.git("commit", "-qm", name)
                    if release is not None:
                        self.assertEqual(self.decide()["release"], release)
                    self.git("tag", "-f", "2024.2.29")

    def test_test_plugin_changes_are_ignored_but_shared_properties_are_not(self):
        for tool, shared, expected in [("1", "1", None), ("2", "1", "false"), ("2", "2", "true")]:
            (self.root / "pom.xml").write_text(f"""<project xmlns="http://maven.apache.org/POM/4.0.0">
                <properties><tool>{tool}</tool><shared>{shared}</shared></properties>
                <build><plugins><plugin><artifactId>maven-surefire-plugin</artifactId>
                <version>${{tool}}</version></plugin></plugins></build>
                <dependencies><dependency><version>${{shared}}</version><scope>test</scope></dependency>
                <dependency><version>${{shared}}</version></dependency></dependencies></project>""")
            self.git("add", "pom.xml")
            self.git("commit", "-qm", "dependencies")
            if expected:
                self.assertEqual(self.decide()["release"], expected)
            self.git("tag", "-f", "2024.2.29")

    def test_missing_release_ref_and_bad_baseline_never_authorize_publication(self):
        self.decide(error=True, BASE="2026.1.1")
        self.decide(error=True, BASE="HEAD")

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
