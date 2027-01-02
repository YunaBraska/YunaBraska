"""Exercise release decisions on real Git history without publishing packages."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import tempfile
import unittest

WORKFLOWS = Path(__file__).resolve().parents[3] / "workflows"


def jobs(file):
    return json.loads(subprocess.check_output([
        "ruby", "-ryaml", "-rjson", "-e",
        'puts JSON.generate(YAML.safe_load(File.read(ARGV[0]), aliases: true).fetch("jobs"))',
        WORKFLOWS / f"wc_{file}.yml"]))


class PackageDelivery(unittest.TestCase):
    def test_only_the_scheduled_coordinator_can_submit_windows_tested_manifests(self):
        flow = jobs("winget")
        for job in ("manifests", "windows"):
            self.assertNotIn("secrets.", json.dumps(flow[job]))
        self.assertEqual("manifests", flow["windows"]["needs"])
        self.assertEqual("windows", flow["submit"]["needs"])
        self.assertIn("github.event_name == 'schedule'", flow["submit"]["if"])
        self.assertIn("github.ref == 'refs/heads/main'", flow["submit"]["if"])
        self.assertIn("github.repository == 'YunaBraska/YunaBraska'", flow["submit"]["if"])
        for job in ("windows", "submit"):
            download = next(step for step in flow[job]["steps"] if "download-artifact@" in step.get("uses", ""))
            self.assertEqual("winget-manifests", download["with"]["name"])

    def test_winget_submits_one_version_and_resumes_only_its_own_draft(self):
        script = WORKFLOWS.parent / "scripts/submit-winget.rb"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "manifests/n/NanoNative/Example/2026.12.28"
            path.mkdir(parents=True)
            for suffix in ("", ".installer", ".locale.en-US"):
                (path / f"NanoNative.Example{suffix}.yaml").write_text(f"PackageName: Example\n# {suffix}\n")
            archive = "https://github.com/YunaBraska/Example/releases/download/2026.12.28/package.zip"
            (path / "NanoNative.Example.installer.yaml").write_text(
                f"Installers:\n- InstallerUrl: {archive}\n  InstallerSha256: {'AB' * 32}\n")
            release = {"tag_name": "2026.12.28", "author": {"login": "nanonative-release-publisher[bot]"},
                       "assets": [{"browser_download_url": archive, "digest": "sha256:" + "ab" * 32}]}
            gh = root / "gh"
            gh.write_text("""#!/usr/bin/env python3
import json, sys
with open("calls", "a") as out:
    print(json.dumps([sys.argv[2], json.load(sys.stdin) if "--input" in sys.argv else sys.argv[1:]]), file=out)
with open("responses") as stream:
    responses = json.load(stream)
print(json.dumps(responses.pop(0)))
with open("responses", "w") as stream:
    json.dump(responses, stream)
""")
            gh.chmod(0o700)

            def submit(*responses, publish=True, success=True):
                (root / "responses").write_text(json.dumps(responses))
                (root / "calls").write_text("")
                result = subprocess.run(["ruby", script, *(["--submit"] if publish else [])], cwd=root,
                    env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"}, text=True, capture_output=True)
                self.assertEqual(success, result.returncode == 0, result.stderr)
                self.assertEqual([], json.loads((root / "responses").read_text()))
                return [json.loads(line)[1] for line in (root / "calls").read_text().splitlines()]

            upstream = {"base": {"oid": "base"}, "versions": {"entries": [{"name": "2026.12.8"}]},
                        "previous": {"nodes": []}}
            state = {"upstream": upstream, "fork": {"branch": None}, "active": {"issueCount": 0}}
            self.assertEqual(2, len(submit({"data": state}, release, publish=False)))
            self.assertEqual(2, len(submit({"data": state}, release | {"tag_name": "2027.1.1"})))
            submit({"data": state}, release | {"assets": []}, success=False)
            submit({"data": state}, release | {"assets": [{"browser_download_url": archive, "digest": "other"}]}, success=False)
            submit({"data": state}, release | {"author": {"login": "other"}}, success=False)
            for condition in ({"active": {"issueCount": 1}},
                              {"upstream": upstream | {"previous": {"nodes": [{"state": "CLOSED"}]}}},
                              {"upstream": {"versions": {"entries": [{"name": "2026.12.28"}]}}}):
                self.assertEqual(1, len(submit({"data": state | condition})))
            files = [{"filename": str(f.relative_to(root)), "status": "added",
                      "sha": hashlib.sha1(f"blob {f.stat().st_size}\0".encode() + f.read_bytes()).hexdigest()}
                     for f in path.iterdir()]
            fork = "YunaBraska/winget-pkgs"
            draft = {"number": 123, "html_url": "url", "draft": True, "head": {"sha": "tip", "repo": {"full_name": fork}}}
            commit = {"data": {"createCommitOnBranch": {"commit": {"oid": "tip"}}}}
            calls = submit({"data": state}, release, {}, commit, draft, files, {})
            self.assertTrue(calls[4]["draft"])
            self.assertEqual(["pr", "ready", "123", "--repo", "microsoft/winget-pkgs"], calls[-1])
            existing = {"number": 123, "url": "url", "state": "OPEN", "isDraft": True, "headRefOid": "tip",
                        "headRepository": {"nameWithOwner": fork}}
            retry = {"data": {"upstream": upstream | {"previous": {"nodes": [existing]}},
                              "active": {"issueCount": 1}, "fork": {"branch": {"target": {"oid": "tip"}}}}}
            self.assertEqual(calls[-1], submit(retry, release, files, {})[-1])
            submit(retry, release, files[:-1], success=False)
            submit(retry, release, files[:-1] + [files[-1] | {"sha": "changed"}], success=False)
            orphan = {"data": state | {"fork": retry["data"]["fork"]}}
            resume = submit(orphan, release, {"ahead_by": 1, "files": files}, draft, files, {})
            self.assertEqual(calls[-1], resume[-1])
            submit(orphan, release, {"ahead_by": 1, "files": files[:-1]}, success=False)

    def test_winget_links_each_tested_archive_to_its_own_privacy_page(self):
        steps = jobs("winget")["manifests"]["steps"]
        script = next(step["run"] for step in steps if step.get("id") == "generate")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bucket").mkdir()
            for repo, title in [("podlord", "PodLord"), ("SquadSpeak", "Squad Speak")]:
                source = f"https://github.com/YunaBraska/{repo}"
                package = {"version": "2026.12.28", "description": "Chat: local or remote", "license": "MIT",
                           "homepage": f"https://yunabraska.github.io/{repo}/", "checkver": {"github": source},
                           "architecture": {"64bit": {"url": source + "/releases/download/2026.12.28/app.zip",
                                            "hash": "ab" * 32, "shortcuts": [["bin\\app.exe", title]]}}}
                path = root / "bucket" / (repo.lower() + ".json")
                path.write_text(json.dumps(package))

            def generate():
                return subprocess.run(["ruby", "-e", script], cwd=root, capture_output=True, text=True)

            result = generate()
            self.assertEqual(0, result.returncode, result.stderr)
            for repo, name in [("podlord", "PodLord"), ("SquadSpeak", "SquadSpeak")]:
                folder = root / "manifests/n/NanoNative" / name / "2026.12.28"
                files = sorted(folder.glob("*.yaml"))
                self.assertEqual(3, len(files))
                docs = json.loads(subprocess.check_output(["ruby", "-ryaml", "-rjson", "-e",
                    'puts JSON.generate(ARGV.map { |f| YAML.safe_load(File.read(f)) })', *files]))
                by_type = {doc["ManifestType"]: doc for doc in docs}
                locale = by_type["defaultLocale"]
                self.assertEqual("NanoNative." + name, locale["PackageIdentifier"])
                self.assertEqual(f"https://yunabraska.github.io/{repo}/privacy.html", locale["PrivacyUrl"])
                self.assertEqual(by_type["version"]["DefaultLocale"], locale["PackageLocale"])
                self.assertEqual("bin/app.exe", by_type["installer"]["NestedInstallerFiles"][0]["RelativeFilePath"])
                self.assertTrue(all(b"\r\n" in file.read_bytes() for file in files))

            for bad in [{"homepage": ""}, {"homepage": "https://yunabraska.github.io/podlord/"},
                        {"version": "2026.12.28-SNAPSHOT"}, {"checkver": {"github": "SquadSpeak"}}]:
                with self.subTest(bad=bad):
                    path.write_text(json.dumps(package | bad))
                    self.assertNotEqual(0, generate().returncode)

    def test_winget_rejects_missing_or_unavailable_privacy_links(self):
        steps = jobs("winget")["manifests"]["steps"]
        check = next(step["run"] for step in steps if step.get("id") == "privacy")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            curl = root / "curl"
            curl.write_text('#!/bin/sh\nprintf "%s" "$STATUS"\n')
            curl.chmod(0o700)
            locale = root / "manifests/example.locale.en-US.yaml"
            locale.parent.mkdir()
            for url, status, ok in [("", "200", False), ("other/privacy.html", "200", False), ("privacy.html", "404", False),
                                    ("privacy.html", "302", False), ("privacy.html", "200", True)]:
                locale.write_text("PackageUrl: https://example.org/\n" +
                                  ("PrivacyUrl: https://example.org/" + url if url else ""))
                result = subprocess.run(["ruby", "-ryaml", "-e", check], cwd=root, capture_output=True,
                    env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "STATUS": status})
                self.assertEqual(ok, result.returncode == 0, (url, status))

    def test_snap_publishes_only_tested_archives_of_the_latest_trusted_release(self):
        flow = jobs("snap_package")
        upload = flow["publish"]
        self.assertEqual("package", upload["needs"])
        self.assertNotIn("secrets.", json.dumps(flow["package"]))
        self.assertIn("github.event.inputs.target == 'snap'", upload["if"])
        self.assertIn("github.event_name == 'release'", upload["if"])
        self.assertEqual("stable", upload["steps"][-1]["with"]["release"])
        gate = upload["steps"][0]["run"]
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp, "gh")
            gh.write_text('#!/bin/sh\n[ "$1 $2" = "release view" ] || exit 1\necho "$LATEST"\n')
            gh.chmod(0o700)
            for latest, allowed in [("2026.12.22", True), ("2026.12.23", False), ("", False)]:
                result = subprocess.run(["sh", "-eu", "-c", gate], capture_output=True,
                    env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "example/app",
                         "VERSION": "2026.12.22", "LATEST": latest})
                self.assertEqual(result.returncode == 0, allowed, latest)

    def test_only_qualified_java_builds_publish_and_registries_cannot_block_github(self):
        flow = jobs("java_delivery")
        self.assertEqual("build", jobs("java_release")["native"]["needs"])
        self.assertEqual("build", flow["github"]["needs"])
        self.assertEqual(["build", "github"], flow["distribute"]["needs"])
        self.assertIn("needs.github.result == 'success'", flow["distribute"]["if"])
        self.assertIn("needs.build.outputs.dry_run == 'true'", flow["distribute"]["if"])
        self.assertIn("needs.build.outputs.dry_run == 'false'", flow["github"]["if"])
        self.assertIn("github.event.repository.default_branch", flow["distribute"]["if"])
        self.assertIn("endsWith(needs.build.outputs.version, '-SNAPSHOT')", flow["distribute"]["if"])
        flow = jobs("java_publish")
        for target in ("central", "packages", "docker"):
            job = flow[target]
            self.assertNotIn("needs", job)
            self.assertIn("inputs.", job["if"])
            self.assertNotEqual("write", job["permissions"].get("contents"))
        self.assertEqual(["central"], [k for k, v in flow.items() if "secrets" in v])

    def test_publisher_reports_failed_snapshot_even_when_maven_mentions_http_429(self):
        for target in ("central", "github_packages"):
            step = jobs("java_publish_" + target)["publish"]["steps"][-1]
            script = step["run"].replace("${{ steps.java_info.outputs.project_version }}", "1.2.3-SNAPSHOT")
            script = script.replace("${{ github.repository }}", "owner/project")
            failed = """sh -c 'echo "from/to central HTTP Status: 429" >&2; exit 1' --"""
            result = subprocess.run(["sh", "-ec", "sleep() { :; }\n" + script.replace("${{ steps.java_info.outputs.cmd }}", failed)],
                                    text=True, capture_output=True)
            self.assertEqual(1, (result.stdout + result.stderr).count("HTTP Status: 429"))
            self.assertNotEqual(0, result.returncode)

    def test_java_publishers_reuse_the_build_cache_after_version_stamping(self):
        for workflow in ("build_common", "publish_central", "publish_github_packages"):
            job, = jobs("java_" + workflow).values()
            setup = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/setup-java@"))
            self.assertEqual(".mvn/ci-dependencies", setup["with"].get("cache-dependency-path"))
            if workflow == "build_common":
                commit = next(step for step in job["steps"] if step.get("id") == "commit_info")
                self.assertIn(".mvn", job["steps"][-1]["with"]["path"].splitlines())
                with tempfile.TemporaryDirectory() as work:
                    def key():
                        subprocess.run(["sh", "-ec", commit["run"]], cwd=work, check=True, capture_output=True,
                                       env={**os.environ, "GITHUB_OUTPUT": os.devnull})
                        return (Path(work) / ".mvn/ci-dependencies").read_bytes()

                    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
                    pom = Path(work) / "pom.xml"
                    pom.write_text("<version>1</version>")
                    subprocess.run(["git", "add", "pom.xml"], cwd=work, check=True)
                    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                    "commit", "-qm", "base"], cwd=work, check=True)
                    original = key()
                    pom.write_text("<version>2-SNAPSHOT</version>")
                    self.assertEqual(original, key())
                    pom.write_text("<dependencies/>")
                    subprocess.run(["git", "add", "pom.xml"], cwd=work, check=True)
                    self.assertNotEqual(original, key())

    def test_publisher_gets_the_checked_out_revision_even_for_a_custom_ref(self):
        for kind in ("java", "node"):
            with self.subTest(kind=kind):
                job, = jobs(kind + "_build_common").values()
                checkout = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@"))
                self.assertIn("inputs.ref", checkout["with"]["ref"])
                self.assertEqual(job["outputs"]["commit_sha"], "${{ steps." + checkout["id"] + ".outputs.commit }}")

    def test_date_versions_come_from_the_same_action_as_app_versions(self):
        job, = jobs("java_build_common").values()
        self.assertEqual("$/.github/actions/app-version",
                         next(s["uses"] for s in job["steps"] if s.get("id") == "date_info"))

    def test_all_package_workflows_use_the_same_change_gate(self):
        for kind, job in [("java", "plan"), ("node", "version")]:
            step = next(s for s in jobs(kind + "_release")[job]["steps"] if s.get("id") == "impact")
            self.assertEqual(step["uses"], "$/.github/actions/app-version/impact")
            self.assertEqual(step["with"]["force"], "${{ inputs.force }}")

    def test_java_upstream_version_cannot_bypass_the_gate_or_republish_a_tag(self):
        plan = jobs("java_release")["plan"]
        step = next(s for s in plan["steps"] if s.get("id") == "release_info")
        with tempfile.TemporaryDirectory() as work:
            def git(*args):
                subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                               cwd=work, check=True)

            git("init", "-q", "-b", "main")
            git("commit", "-qm", "base", "--allow-empty")
            git("tag", "2.12.0")
            for version, eligible, expected in [
                    ("", "", "true"), ("", "true", "false"), ("", "false", "true"),
                    ("2.12.0", "true", "true"), ("2.12.1", "false", "true"), ("2.12.1", "true", "false")]:
                out = Path(work) / "output"
                result = subprocess.run(["sh", "-ec", step["run"]], cwd=work, capture_output=True, text=True,
                    env={**os.environ, "GITHUB_OUTPUT": str(out), "ELIGIBLE": eligible,
                         "INVALID_UPSTREAM": "false", "UPSTREAM_VERSION": version})
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertIn("dry_run=" + expected, out.read_text().splitlines())
                out.unlink()
            result = subprocess.run(["sh", "-ec", step["run"]], cwd=work, capture_output=True, text=True,
                                    env={"INVALID_UPSTREAM": "true", "GITHUB_OUTPUT": str(out)})
            self.assertNotEqual(0, result.returncode)
            self.assertIn("Invalid upstream version", result.stderr)
            self.assertFalse(out.exists())
