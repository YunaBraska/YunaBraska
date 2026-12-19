import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[4]


class SigningScopeTest(unittest.TestCase):
    def test_builds_share_job_scoped_signing_and_always_clean_up(self):
        for workflow in ("wc_cpp_macos_build", "wc_swift_build_common", "wc_dotnet_build_native"):
            with self.subTest(workflow=workflow):
                source = (ROOT / ".github/workflows" / (workflow + ".yml")).read_text()
                self.assertIn("uses: $/.github/actions/apple-signing", source)
                self.assertIn("MACOS_SIGNING_KEYCHAIN", source)
                self.assertIn("uses: $/.github/actions/apple-signing/cleanup", source.split("if: always()")[-1])
                self.assertNotIn("security create-keychain", source)
                self.assertNotIn("security default-keychain", source)
                self.assertNotIn("security list-keychains", source)

    def test_unsigned_and_incomplete_credentials_never_touch_the_keychain(self):
        directory = ROOT / ".github/actions/apple-signing"
        body = (directory / "import.sh").read_text()
        action = "\n".join(p.read_text() for p in directory.rglob("*.sh"))
        self.assertNotIn("security default-keychain", action)
        self.assertNotIn("security list-keychains", body)
        for credentials, valid in [({}, True), ({"REQUIRE_NOTARY": "true"}, False), ({"CERTIFICATE": "partial"}, False),
                                   ({"NOTARY_KEY_ID": "id"}, False), ({"CERTIFICATE_PASSWORD": "partial"}, False)]:
            with self.subTest(credentials=credentials), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "output"
                env = dict(PATH=directory, RUNNER_TEMP=directory, GITHUB_OUTPUT=str(output), REQUIRE_NOTARY="false", DISTRIBUTION="developer-id",
                           CERTIFICATE="", CERTIFICATE_PASSWORD="", NOTARY_KEY="", NOTARY_KEY_ID="", NOTARY_ISSUER="")
                result = subprocess.run(["/bin/sh", "-ec", body], env=env | credentials, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0 if valid else 1, result.stderr)
                if valid:
                    self.assertIn("identity=-", output.read_text().splitlines())
                else:
                    self.assertFalse(output.exists())
                    self.assertTrue(result.stderr.startswith("Developer ID"), result.stderr)


REVISION = "a" * 40
VERSION = "2026.11.16"

# GitHub is the external boundary. Execute the real publisher shell, including
# its credential selection and cleanup, against a small stateful gh substitute.
GH = r'''
import json, os, pathlib, sys
state_file = pathlib.Path("state.json")
state = json.loads(state_file.read_text())
args = sys.argv[1:]
token = os.environ.get("GH_TOKEN", "")
state["calls"].append({"args": args, "token": token})
def finish(code=0, error=""):
    state_file.write_text(json.dumps(state))
    if error:
        print(error, file=sys.stderr)
    sys.exit(code)
if args[:2] == ["release", "view"]:
    finish(1, "HTTP 404: release not found")
if args[0] == "api":
    finish(0 if state["tag"] else 1)
if token != state["accepted_token"]:
    finish(1, "HTTP 403: Resource not accessible by integration")
if args[:2] == ["release", "create"]:
    assert args[2] == "2026.11.16"
    assert args[args.index("--target") + 1] == "a" * 40
    assert args[args.index("--title") + 1] == "2026.11.16"
    assert "--draft" in args
    state["draft"] = True
    state["tag"] = True
elif args[:2] == ["release", "upload"]:
    if state["fail_upload"]:
        finish(1, "Upload failed")
    assert all(pathlib.Path("dist", name).is_file() for name in ["app.zip", "app.dmg", "appcast.xml"])
    assert all("dist/" + name in args for name in ["app.zip", "app.dmg", "appcast.xml"])
    state["uploaded"] = True
elif args[:2] == ["release", "edit"]:
    assert (state["uploaded"] or not state["assets"]) and "--draft=false" in args
    state["published"] = True
    state["draft"] = False
elif args[:2] == ["release", "delete"]:
    state["draft"] = False
    if "--cleanup-tag" in args:
        state["tag"] = False
else:
    finish(2, "Unexpected gh command")
finish()
'''


class CanonicalReleaseTest(unittest.TestCase):
    def test_unchanged_weekly_release_does_not_spend_mac_runner_time(self):
        workflow = (ROOT / ".github/workflows/wc_swift_release.yml").read_text()
        job = workflow.split("\n  build:\n", 1)[1].split("\n  macos-upgrade:", 1)[0]
        self.assertIn("if: needs.mode.outputs.dry_run == 'false'", job)
        self.assertIn("version: ${{ needs.mode.outputs.version }}", job)
        self.assertIn("uses: $/.github/actions/app-version", workflow)
        self.assertIn("uses: ./.github/workflows/wc_github_create_release.yml", workflow)
        self.assertIn("artifact_name: build-workspace", workflow)

    def test_signed_preflight_only_accepts_manual_default_branch_with_update_key(self):
        workflow = (ROOT / ".github/workflows/wc_swift_release.yml").read_text()
        step = workflow.split('id: release_info\n', 1)[1].split('\n  build:', 1)[0]
        script = textwrap.dedent(step.split("        run: |\n", 1)[1])
        for event, ref, key, expected in (
            ("workflow_dispatch", "refs/heads/main", "public-key", 0),
            ("schedule", "refs/heads/main", "public-key", 1),
            ("workflow_dispatch", "refs/heads/topic", "public-key", 1),
            ("workflow_dispatch", "refs/heads/main", "", 1),
        ):
            with self.subTest(event=event, ref=ref, key=key), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "output"
                env = dict(os.environ, PREFLIGHT="true", TRIGGER=event, DEFAULT_BRANCH="main",
                           GITHUB_REF=ref, UPDATE_PUBLIC_KEY=key, GITHUB_OUTPUT=str(output))
                result = subprocess.run(["sh", "-c", script], env=env, text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 0:
                    self.assertEqual(output.read_text(), "dry_run=false\n")
                else:
                    self.assertFalse(output.exists())
        candidate, package = workflow.split("\n  candidate:\n")[1].split("\n  app_store_package:")
        self.assertNotIn("inputs.macos_preflight", candidate)
        self.assertIn("inputs.app_store_bundle_id != ''", candidate)
        self.assertIn("if: inputs.macos_preflight == false && needs.candidate.outputs.build == ''", package)
        self.assertIn("needs: app_store_package\n    if: needs.app_store_package.result == 'success'", package)
        self.assertIn("needs.candidate.result == 'success'", workflow)
        self.assertIn("needs.candidate.outputs.build != '' || needs.app_store_upload.result == 'success'", workflow)
        self.assertIn("!inputs.macos_preflight &&", workflow.split("\n  release:\n")[1])

    def publish(self, custom_token="", historical=False, fail_upload=False, existing_tag=False, version=VERSION,
                assets=True, notes_file="", notes_prefix=""):
        caller = (ROOT / ".github/workflows/wc_swift_release.yml").read_text()
        publisher = (ROOT / ".github/workflows/wc_github_create_release.yml").read_text()
        release_job = caller.split("\n  release:\n", 1)[1]
        forwarded = re.search(r"^      RELEASE_TOKEN: \$\{\{ secrets.RELEASE_TOKEN \}\}$", release_job, re.MULTILINE)
        values = {
            "github.token": "github-token",
            "secrets.RELEASE_TOKEN": custom_token if forwarded else "",
            "github.repository": "example/app",
            "inputs.artifact_name": "build-workspace" if assets else "",
            "inputs.artifact_path": "dist",
            "inputs.release_notes_file": notes_file,
            "inputs.release_notes_prefix": notes_prefix,
            "inputs.version": version,
            "inputs.commit_sha": REVISION,
        }

        def render(value):
            def expression(match):
                return next((values[key.strip()] for key in match[1].split("||") if values[key.strip()]), "")
            return re.sub(r"\$\{\{ (.*?) \}\}", expression, value)

        step = publisher.split('      - name: "🏷️ GitHub Release', 1)[1]
        script = textwrap.dedent(step.split("        run: |\n", 1)[1])
        environment = {"PATH": os.environ["PATH"]}
        if "        env:\n" in step:
            block = step.split("        env:\n", 1)[1].split("        run:", 1)[0]
            for line in block.splitlines():
                key, value = line.strip().split(": ", 1)
                environment[key] = render(value)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            gh = directory / "gh"
            gh.write_text(f"#!{sys.executable}\n" + textwrap.dedent(GH))
            gh.chmod(0o755)
            environment["PATH"] = str(directory) + os.pathsep + environment["PATH"]
            if assets:
                (directory / "dist").mkdir()
                for name in ("app.zip", "app.dmg", "appcast.xml"):
                    (directory / "dist" / name).write_text("tested artifact")
                if notes_file:
                    (directory / "dist" / notes_file).write_text("release notes")
            state_file = directory / "state.json"
            state_file.write_text(json.dumps({
                "accepted_token": "publisher-token" if historical else "github-token",
                "tag": existing_tag, "draft": False, "published": False,
                "uploaded": False, "calls": [], "fail_upload": fail_upload, "assets": assets,
            }))
            result = subprocess.run(["/bin/sh", "-c", render(script)], cwd=directory,
                                    env=environment, text=True, capture_output=True, timeout=10)
            state = json.loads(state_file.read_text())
        self.assertNotIn("publisher-token", result.stdout + result.stderr)
        self.assertNotIn("expired-token", result.stdout + result.stderr)
        return result, state

    def test_historical_revision_uses_existing_publisher_token(self):
        result, state = self.publish("publisher-token", historical=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(state["published"])
        self.assertEqual({call["token"] for call in state["calls"]}, {"publisher-token"})

    def test_default_token_still_publishes_ordinary_revision(self):
        result, state = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(state["published"])

    def test_rejected_publisher_does_not_fall_back(self):
        result, state = self.publish("expired-token")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(state["published"])
        self.assertEqual({call["token"] for call in state["calls"]}, {"expired-token"})

    def test_upload_failure_cleans_own_draft_and_tag_with_publisher_token(self):
        result, state = self.publish("publisher-token", historical=True, fail_upload=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(state["published"])
        self.assertFalse(state["draft"])
        self.assertFalse(state["tag"])
        self.assertEqual(state["calls"][-1]["args"][:2], ["release", "delete"])
        self.assertEqual(state["calls"][-1]["token"], "publisher-token")

    def test_upload_failure_keeps_preexisting_tag(self):
        result, state = self.publish("publisher-token", historical=True, fail_upload=True, existing_tag=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(state["tag"])
        self.assertFalse(state["draft"])
        self.assertEqual(state["calls"][-1]["args"][:2], ["release", "delete"])
        self.assertEqual(state["calls"][-1]["token"], "publisher-token")
        self.assertNotIn("--cleanup-tag", state["calls"][-1]["args"])

    def test_snapshot_never_creates_a_github_release(self):
        for version in ("2026.011.16", "2026.11.16-SNAPSHOT", "2026.11.16-snapshot.1"):
            with self.subTest(version=version):
                result, state = self.publish(version=version)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(state["calls"], [])

    def test_release_without_assets_publishes_the_exact_version(self):
        result, state = self.publish(assets=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(state["published"])
        self.assertFalse(any(call["args"][:2] == ["release", "upload"] for call in state["calls"]))

    def test_generated_notes_can_start_with_a_product_compatibility_notice(self):
        prefix = "## Compatibility\n\n- Requires macOS 14 or later."
        result, state = self.publish(notes_prefix=prefix)
        self.assertEqual(result.returncode, 0, result.stderr)
        create = next(call["args"] for call in state["calls"] if call["args"][:2] == ["release", "create"])
        self.assertIn("--notes", create)
        self.assertEqual(create[create.index("--notes") + 1], prefix)
        self.assertIn("--generate-notes", create)

    def test_note_prefix_and_complete_notes_file_are_mutually_exclusive(self):
        result, state = self.publish(notes_file="notes.md", notes_prefix="Compatibility")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(state["calls"], [])


if __name__ == "__main__":
    unittest.main()
