import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[4]


class SparkleTransitionTest(unittest.TestCase):
    def test_preflight_serves_the_current_feed_after_rotation(self):
        select = runpy.run_path(str(ROOT / ".github/scripts/macos/sparkle-upgrade.py"))["prepare_candidate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            feed = '<rss><channel><item><enclosure url="http://127.0.0.1:8765/App.dmg"/></item></channel></rss>'
            (root / "appcast-v2.xml").write_text(feed)
            self.assertEqual(root / "App.dmg", select(root))
            self.assertEqual(feed, (root / "appcast.xml").read_text())

    def test_release_checks_the_exact_bridge_payload_without_publishing_a_local_feed(self):
        select = runpy.run_path(str(ROOT / ".github/scripts/macos/sparkle-upgrade.py"))["prepare_candidate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "upgrade-test" / "appcast.xml"
            local.parent.mkdir()
            public = "https://github.com/example/app/releases/download/2026.1.2/"
            feed = '<rss><channel><item><enclosure url="{}"/></item></channel></rss>'
            for name in ("appcast.xml", "appcast-v2.xml"):
                (root / name).write_text(feed.format(public + "App.dmg"))
            for wrong in ("http://127.0.0.1:8765/Other.dmg", public + "App.dmg"):
                local.write_text(feed.format(wrong))
                with self.assertRaises(RuntimeError):
                    select(root)
            local.write_text(feed.format("http://127.0.0.1:8765/App.dmg"))
            self.assertEqual(root / "App.dmg", select(root))
            self.assertEqual(local.read_bytes(), (root / "appcast.xml").read_bytes())
            self.assertEqual(feed.format(public + "App.dmg"), (root / "appcast-v2.xml").read_text())

    def test_signed_feed_rejects_an_archive_for_another_architecture_before_signing(self):
        import base64
        import plistlib
        import zipfile
        script = ROOT / ".github/actions/apple-signing/sparkle/sparkle.py"
        public = base64.b64encode(bytes(32)).decode()
        env = dict(PATH=os.environ["PATH"], SPARKLE_ROOT="/unused", GITHUB_REPOSITORY="example/Mac",
                   UPDATE_PRIVATE_KEY=base64.b64encode(bytes(range(32))).decode(), UPDATE_PUBLIC_KEY=public)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "app.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("App.app/Contents/Info.plist", plistlib.dumps(dict(
                    SUFeedURL="https://github.com/example/Mac/releases/latest/download/appcast-macos-arm64.xml",
                    SUPublicEDKey=public, SURequireSignedFeed=True, SUVerifyUpdateBeforeExtraction=True)))
            result = subprocess.run([sys.executable, "-I", script, "feed", archive, "--arch", "x64"],
                                    text=True, env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Archive does not match", result.stderr)
            self.assertNotIn(env["UPDATE_PRIVATE_KEY"], result.stdout + result.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [archive])

    def test_bridge_requires_the_new_feed_and_the_same_signed_disk_image(self):
        check = runpy.run_path(str(ROOT / ".github/scripts/macos/sparkle-upgrade.py"))["check_bridge"]
        url = "https://github.com/example/app/releases/latest/download/"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def feed(asset):
                return f'<rss><channel><item><enclosure url="http://127.0.0.1:8765/{asset}"/></item></channel></rss>'
            (root / "appcast.xml").write_text(feed("App.dmg"))
            next_feed = root / "appcast-v2.xml"
            next_feed.write_text(feed("App.dmg"))
            check(root, url + "appcast.xml", url + "appcast-v2.xml")
            for wrong in ("appcast.xml", "other.xml"):
                with self.assertRaises(RuntimeError):
                    check(root, url + "appcast.xml", url + wrong)
            next_feed.write_text(feed("Other.dmg"))
            with self.assertRaises(RuntimeError):
                check(root, url + "appcast.xml", url + "appcast-v2.xml")

    def test_only_the_staged_key_can_replace_a_key_under_the_same_certificate(self):
        check = runpy.run_path(str(ROOT / ".github/scripts/macos/sparkle-upgrade.py"))["check_update_keys"]
        for staged, candidate, same_cert, accepted in (
            ("", "current", False, True),
            ("", "other", True, False),
            ("next", "current", True, False),
            ("next", "other", True, False),
            ("next", "next", False, False),
            ("next", "next", True, True),
        ):
            with self.subTest(staged=staged, candidate=candidate, same_cert=same_cert):
                if accepted:
                    check("current", candidate, staged, same_cert)
                else:
                    with self.assertRaises(RuntimeError):
                        check("current", candidate, staged, same_cert)


class SigningScopeTest(unittest.TestCase):
    def test_update_signing_rejects_missing_or_mismatched_keys_without_writing_them(self):
        import base64
        action = (ROOT / ".github/actions/apple-signing/check-updates/action.yml").read_text()
        check = textwrap.dedent(action.split("run: |\n", 1)[1])
        def pair():
            key = subprocess.check_output(["openssl", "genpkey", "-algorithm", "ED25519", "-outform", "DER"])
            public = subprocess.check_output(["openssl", "pkey", "-inform", "DER", "-pubout", "-outform", "DER"], input=key)
            return tuple(base64.b64encode(k[-32:]).decode() for k in (key, public))
        seed, public = pair()
        old, previous = pair()
        for secret, key, bridge, prior, ready, valid in (
            (seed, public, "", "", "true", True),
            (seed + "\n", public, "", "", "true", True),
            (seed, public, old, previous, "true", True),
            (seed, public, "", previous, "true", False),
            (seed, public, seed, previous, "true", False),
            (seed, public, seed, public, "true", False),
            (old, public, "", "", "true", False),
            ("", public, "", "", "true", False),
            ("not-base64", public, "", "", "true", False),
            (seed, "", "", "", "true", False),
            (seed, public, "", "", "false", False),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                env = dict(PATH=os.environ["PATH"], RUNNER_TEMP=tmp, MACOS_DISTRIBUTION_READY=ready,
                           UPDATE_PRIVATE_KEY=secret, UPDATE_PUBLIC_KEY=key, BRIDGE_KEY=bridge, BRIDGE_PUBLIC_KEY=prior,
                           BRIDGE_REQUIRED="true" if prior else "false")
                result = subprocess.run([sys.executable, "-I", "-c", check], cwd=tmp, env=env, capture_output=True)
                self.assertEqual(result.returncode == 0, valid, result.stderr)
                for private in (seed, old):
                    self.assertNotIn(private.encode(), result.stdout + result.stderr)
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_builds_share_job_scoped_signing_and_always_clean_up(self):
        for workflow in ("wc_cpp_macos_build", "wc_swift_build_common"):
            with self.subTest(workflow=workflow):
                source = (ROOT / ".github/workflows" / (workflow + ".yml")).read_text()
                self.assertIn("uses: $/.github/actions/apple-signing", source)
                self.assertIn("MACOS_SIGNING_KEYCHAIN", source)
                cleanup = "uses: $/.github/actions/apple-signing/cleanup"
                self.assertRegex(source, r"if: always\(\) && steps.signing.outputs.keychain != ''\s+" + re.escape(cleanup))
                steps = ["🧪 Test", "id: signing", "📦 Package", cleanup, "📦 Upload Build Artifact"]
                self.assertEqual(sorted(steps, key=source.index), steps)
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

# GitHub is the external boundary. Execute the real publisher step, including
# its credential selection and cleanup, against a small stateful gh substitute.
GH = r'''
import hashlib, json, os, pathlib, sys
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
    if state["draft"] and args[3:] == ["--json", "assets"]:
        print(json.dumps({"assets": state["files"]}))
        finish()
    finish(1, "HTTP 404: release not found")
if args[0] == "api":
    if args[1] == "repos/example/app/releases/tags/2026.11.9":
        print(json.dumps({"draft": False, "prerelease": False, "assets": [
            {"name": "appcast.xml", "digest": state["original"]},
            {"name": "appcast-v2.xml"}, {"name": "old.dmg", "size": 42}]}))
        finish()
    if "/releases?" in args[1]:
        assert "--paginate" in args and state["version"] in args[-1]
        if state["existing"]:
            print(str(state["draft"]).lower())
        finish()
    if state["tag_error"]:
        finish(1, "Tag lookup failed")
    if "/commits/" in args[1]:
        print(state["tag_revision"])
        if "--paginate" in args:
            print(state["tag_revision"])
        finish()
    assert "matching-refs" in args[1]
    if state["tag"]:
        print("refs/tags/" + state["version"])
    finish()
if token != state["accepted_token"]:
    finish(1, "HTTP 403: Resource not accessible by integration")
if args[:2] == ["release", "create"]:
    assert args[2] == state["version"]
    assert args[args.index("--target") + 1] == "a" * 40
    assert args[args.index("--title") + 1] == state["version"]
    assert "--draft" in args
    state["draft"] = True
    state["tag"] = True
elif args[:2] == ["release", "upload"]:
    if state["fail_upload"]:
        finish(1, "Upload failed")
    assert all(pathlib.Path("dist", name).is_file() for name in ["app.zip", "app.dmg", "appcast.xml"])
    assert all("dist/" + name in args for name in ["app.zip", "app.dmg", "appcast.xml"])
    state["files"] = [dict(name=p.name, digest="sha256:" + hashlib.sha256(p.read_bytes()).hexdigest(),
                           state="uploaded") for p in map(pathlib.Path, args[3:])]
    if state["corrupt"]:
        state["files"][0]["digest"] = "sha256:" + "0" * 64
    state["uploaded"] = True
elif args[:2] == ["release", "edit"]:
    assert (state["uploaded"] or not state["assets"]) and "--draft=false" in args
    state["published"] = True
    state["draft"] = False
    if state["lost_reply"]:
        finish(1, "Connection closed after publication")
elif args[:2] == ["release", "delete"]:
    state["draft"] = False
    if "--cleanup-tag" in args:
        state["tag"] = False
else:
    finish(2, "Unexpected gh command")
finish()
'''


class CanonicalReleaseTest(unittest.TestCase):
    def test_delivery_modes_require_main_and_only_release_can_force_publication(self):
        plan = (ROOT / ".github/workflows/wc_app_plan.yml").read_text()
        script = textwrap.dedent(plan.split("        run: |\n", 1)[1])
        for mode, trigger, branch, force, publish, expected in (
            ("snapshot", "push", "main", "false", "false", "snapshot"),
            ("snapshot", "workflow_dispatch", "main", "false", "false", "snapshot"),
            ("preflight", "workflow_dispatch", "main", "false", "false", "preflight"),
            ("release", "workflow_dispatch", "main", "true", "true", "release"),
            ("release", "workflow_dispatch", "main", "false", "false", ""),
            ("preflight", "push", "main", "false", "false", None),
            ("preflight", "workflow_dispatch", "main", "true", "false", None),
            ("release", "push", "main", "false", "true", None),
            ("snapshot", "pull_request", "main", "false", "false", None),
            ("snapshot", "push", "topic", "false", "false", None),
            ("preflight", "workflow_dispatch", "topic", "false", "false", None),
            ("release", "workflow_dispatch", "topic", "true", "true", None),
            ("typo", "workflow_dispatch", "main", "false", "false", None),
        ):
            with self.subTest(mode=mode, trigger=trigger, branch=branch, force=force), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "output"
                env = dict(os.environ, MODE=mode, TRIGGER=trigger, DEFAULT_BRANCH="main", FORCE=force,
                           GITHUB_REF="refs/heads/" + branch, PUBLISH=publish, GITHUB_OUTPUT=str(output))
                result = subprocess.run(["sh", "-c", script], env=env, text=True, capture_output=True, timeout=10)
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(output.exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(output.read_text(), "mode=" + expected + "\n")

    def test_unchanged_weekly_release_does_not_spend_mac_runner_time(self):
        workflow = (ROOT / ".github/workflows/wc_swift_release.yml").read_text()
        job = workflow.split("\n  build:\n", 1)[1].split("\n  macos-upgrade:", 1)[0]
        self.assertIn("if: needs.plan.outputs.mode != ''", job)
        self.assertIn("version: ${{ needs.plan.outputs.version }}", job)
        self.assertIn("uses: ./.github/workflows/wc_app_delivery.yml", workflow)
        self.assertIn("artifact_name: build-workspace", workflow)

    def test_preview_can_replace_only_the_unsigned_push_build(self):
        workflows = ROOT / ".github/workflows"
        plan = (workflows / "wc_app_plan.yml").read_text()
        swift = (workflows / "wc_swift_release.yml").read_text()
        common = (workflows / "wc_swift_build_common.yml").read_text()
        self.assertIn("inputs.mode == 'snapshot' && github.event_name == 'push' && job.workflow_sha", plan)
        self.assertIn("github.event.pull_request.head.repo.id == github.event.repository.id", common)
        self.assertIn("needs.plan.outputs.mode != '' && !needs.plan.outputs.verified_run", swift)
        self.assertIn("needs.build.result == 'skipped' && inputs.mode == 'snapshot' && needs.plan.outputs.verified_run", swift)
        self.assertNotIn("verified_run", swift.split("uses: ./.github/workflows/wc_app_delivery.yml")[1])

    def test_only_the_release_job_can_request_a_single_repository_token(self):
        workflow = (ROOT / ".github/workflows/wc_app_delivery.yml").read_text()
        other, release = workflow.split("\n  release:\n")
        self.assertNotIn("RELEASE_APP_PRIVATE_KEY", other)
        self.assertNotIn("RELEASE_TOKEN", workflow)
        for expected in ("inputs.mode == 'release'", "name: app-release", "deployment: false",
                         "uses: actions/create-github-app-token@", "client-id: ${{ vars.RELEASE_APP_CLIENT_ID }}",
                         "private-key: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}",
                         "repositories: ${{ github.event.repository.name }}",
                         "permission-contents: write", "permission-workflows: write"):
            self.assertIn(expected, release)
        self.assertNotIn("skip-token-revoke", release)

    def publish(self, custom_token=None, historical=False, fail_upload=False, existing_tag=False, version=VERSION,
                assets=True, notes_file="", notes_prefix="", corrupt=False, destination="app.dmg", length=15,
                existing="", tag_error=False, lost_reply=False, tag_revision=REVISION, bridge=None):
        workflow = "wc_github_create_release.yml" if custom_token is None else "wc_app_delivery.yml"
        caller = (ROOT / ".github/workflows" / workflow).read_text()
        publication = caller.split("uses: $/.github/actions/github-release\n", 1)[1]
        publisher = (ROOT / ".github/actions/github-release/action.yml").read_text()
        values = {
            "github.token": "github-token",
            "steps.publisher.outputs.token": custom_token,
            "github.repository": "example/app",
            "inputs.artifact_name": "build-workspace" if assets else "",
            "inputs.artifact_path": "dist",
            "inputs.release_notes_file": notes_file,
            "inputs.release_notes_prefix": notes_prefix,
            "inputs.version": version,
            "inputs.commit_sha": REVISION,
        }

        def render(value):
            return re.sub(r"\$\{\{ (.*?) \}\}", lambda match: values[match[1]] or "", value)

        values["inputs.token"] = render(re.search(r"(?m)^ +token: (.+)$", publication)[1])
        step = publisher.split('    - name: "🏷️ GitHub Release', 1)[1]
        script = textwrap.dedent(step.split("      run: |\n", 1)[1])
        environment = {"PATH": os.environ["PATH"]}
        if "      env:\n" in step:
            block = step.split("      env:\n", 1)[1].split("      run:", 1)[0]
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
                for name in ("app.zip", "app.dmg"):
                    (directory / "dist" / name).write_text("tested artifact")
                (directory / "dist/appcast.xml").write_text(
                    f'<rss><channel><item><enclosure length="{length}" url="https://github.com/example/app/releases/'
                    f'download/{version}/{destination}"/></item></channel></rss>')
                if bridge:
                    old = directory / "dist/appcast.xml"
                    old.rename(directory / "dist/appcast-v2.xml")
                    old.write_text('<rss><channel><item><enclosure length="42" url="https://github.com/'
                                   'example/app/releases/download/2026.11.9/old.dmg"/></item></channel></rss>')
                    original = "sha256:" + hashlib.sha256(old.read_bytes()).hexdigest()
                    if bridge == "changed":
                        old.write_text(old.read_text() + "\n")
                    if bridge == "missing":
                        old.unlink()
                if notes_file:
                    (directory / "dist" / notes_file).write_text("release notes")
            state_file = directory / "state.json"
            state_file.write_text(json.dumps({
                "accepted_token": "publisher-token" if historical else "github-token",
                "original": original if bridge else None,
                "tag": existing_tag or bool(existing), "tag_revision": tag_revision,
                "draft": existing == "draft", "published": existing == "public",
                "existing": existing, "version": version, "tag_error": tag_error, "lost_reply": lost_reply,
                "uploaded": False, "calls": [], "fail_upload": fail_upload, "assets": assets, "corrupt": corrupt,
            }))
            entrypoint = directory / "publish.py"
            entrypoint.write_text(script)
            shell = step.split("      shell: ", 1)[1].splitlines()[0]
            result = subprocess.run(shlex.split(shell.format(entrypoint.name)), cwd=directory,
                                    env=environment, text=True, capture_output=True, timeout=10)
            state = json.loads(state_file.read_text())
        self.assertNotIn("publisher-token", result.stdout + result.stderr)
        self.assertNotIn("expired-token", result.stdout + result.stderr)
        return result, state

    def test_missing_installation_token_does_not_use_the_default_token(self):
        result, state = self.publish("")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(state["calls"], [])

    def test_mismatched_download_or_draft_contents_never_go_public(self):
        for defect in (dict(corrupt=True), dict(destination="missing.zip"), dict(destination="../app.dmg"), dict(length=1)):
            with self.subTest(defect=defect):
                result, state = self.publish("publisher-token", historical=True, **defect)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(state["published"] or state["draft"] or state["tag"])

    def test_only_the_original_bridge_may_accompany_a_current_v2_update(self):
        for bridge, valid in (("original", True), ("changed", False), ("missing", False)):
            with self.subTest(bridge=bridge):
                result, state = self.publish(bridge=bridge)
                self.assertEqual(result.returncode == 0, valid, result.stderr)
                self.assertEqual(state["published"], valid)
                self.assertFalse(state["draft"])

    def test_historical_revision_uses_installation_token(self):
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

    def test_only_a_published_release_counts_as_a_successful_retry(self):
        for existing in ("draft", "public"):
            with self.subTest(existing=existing):
                result, state = self.publish(existing=existing)
                self.assertEqual(result.returncode == 0, existing == "public")
                self.assertTrue(all(c["args"][0] == "api" for c in state["calls"]))

    def test_the_same_tag_on_another_commit_never_qualifies_for_publication(self):
        for existing in ("", "public"):
            with self.subTest(existing=existing):
                result, state = self.publish(existing=existing, existing_tag=True, tag_revision="b" * 40)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(all(c["args"][0] == "api" for c in state["calls"]))

    def test_unknown_tag_ownership_stops_before_creating_a_draft(self):
        result, state = self.publish(tag_error=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(c["args"][:2] == ["release", "create"] for c in state["calls"]))

    def test_snapshot_never_creates_a_github_release(self):
        for version in ("2026.011.16", "2026.11.16-SNAPSHOT", "2026.11.16-snapshot.1", "2026.11.16\ninvalid"):
            with self.subTest(version=version):
                result, state = self.publish(version=version)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(state["calls"], [])

    def test_ambiguous_publish_result_never_deletes_the_release(self):
        result, state = self.publish(lost_reply=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(state["calls"][-1]["args"][:2], ["release", "edit"])

    def test_notes_must_stay_inside_the_artifact(self):
        result, state = self.publish(notes_file="../outside.md")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(state["calls"], [])

    def test_release_notes_are_not_uploaded_as_a_download(self):
        result, state = self.publish(notes_file="./notes.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        upload, = [call for call in state["calls"] if call["args"][:2] == ["release", "upload"]]
        self.assertNotIn("dist/notes.md", upload["args"])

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
