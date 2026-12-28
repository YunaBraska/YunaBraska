import json
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat


SCRIPT = Path(__file__).resolve().parents[3] / "actions/store-candidate/candidate.py"


class StoreCandidateTest(unittest.TestCase):
    def setUp(self):
        self.output = StringIO()
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.env = dict(GITHUB_REPOSITORY="example/app", GITHUB_SHA="a" * 40,
                        GH_TOKEN="test", BUNDLE_ID="org.example.app",
                        VERSION="2026.1.2", GITHUB_EVENT_NAME="release", GITHUB_REF="refs/tags/2026.1.2", PLATFORM="MAC_OS", API_KEY="test", API_ISSUER="test",
                        API_PRIVATE_KEY=self.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode())
        self.run_info = dict(id=73, event="push", head_sha=self.env["GITHUB_SHA"], head_branch="main",
                             conclusion="success", path=".github/workflows/build-merge.yml",
                             referenced_workflows=[{"path": "YunaBraska/YunaBraska/.github/workflows/wc_app_delivery.yml@" + "b" * 40}])
        self.release = dict(tag_name="2026.1.2", name="2026.1.2", target_commitish="a"*40, draft=False,
                            prerelease=False, author={"login": "nanonative-release-publisher[bot]"},
                            published_at="2026-01-02T03:04:05Z")
        self.publisher = dict(self.run_info, path=".github/workflows/release.yml", event="workflow_dispatch", id=81)
        self.job = dict(name="delivery / release", started_at="2026-01-02T03:04:00Z",
                        completed_at="2026-01-02T03:04:08Z", conclusion="success")
        self.build = dict(version="73", processingState="VALID", buildAudienceType="APP_STORE_ELIGIBLE",
                          expired=False, usesNonExemptEncryption=False)
        self.requests = []
        self.runs = [self.run_info]
        self.deliveries = []
        self.artifacts = []
        self.mac_builds = [{"id": "123", "attributes": self.build}]
        self.mobile_builds = []

    def request(self, req, timeout):
        self.assertEqual(req.get_method(), "GET")
        url = urlsplit(req.full_url)
        params = parse_qs(url.query)
        self.requests.append(url.path)
        if url.hostname == "api.github.com":
            self.assertEqual(req.get_header("Authorization"), "Bearer test")
            resource = url.path.removeprefix("/repos/example/app/")
            if resource.startswith("actions/workflows/") or resource == "actions/runs":
                self.assertEqual(params["head_sha"], ["a" * 40])
            data = {"releases/latest": self.release, "git/ref/tags/2026.1.2": {"object": {"sha": "a"*40}},
                    "actions/workflows/release.yml/runs": {"workflow_runs": [self.publisher]},
                    "actions/runs": {"workflow_runs": self.deliveries},
                    "actions/runs/82/artifacts": {"artifacts": self.artifacts},
                    "actions/runs/81/jobs": {"jobs": [self.job]},
                    "actions/workflows/build-merge.yml/runs": {"workflow_runs": self.runs}}[resource]
        else:
            self.assertEqual(url.hostname, "api.appstoreconnect.apple.com")
            token = req.get_header("Authorization").removeprefix("Bearer ")
            claims = jwt.decode(token, self.key.public_key(), algorithms=["ES256"], audience="appstoreconnect-v1")
            self.assertEqual(claims["scope"], [f"GET {url.path}?{url.query}"])
            if url.path == "/v1/apps":
                self.assertEqual(params["filter[bundleId]"], ["org.example.app"])
                data = {"data": [{"id": "42", "attributes": {"bundleId": "org.example.app"}}]}
            else:
                self.assertEqual(url.path, "/v1/builds")
                platform = self.env["PLATFORM"]
                for field, value in (("app", "42"), ("preReleaseVersion.platform", platform),
                                     ("preReleaseVersion.version", self.env["VERSION"])):
                    self.assertEqual(params[f"filter[{field}]"], [value])
                self.assertIn("81", params["filter[version]"][0].split(","))
                data = {"data": self.mac_builds if platform == "MAC_OS" else self.mobile_builds}
        return BytesIO(json.dumps(data).encode())

    def resolve(self):
        self.requests.clear()
        self.output = StringIO()
        with patch.dict(os.environ, self.env, clear=True), patch("urllib.request.urlopen", self.request), redirect_stdout(self.output):
            runpy.run_path(str(SCRIPT), run_name="__main__")
        result = dict(line.split("=", 1) for line in self.output.getvalue().splitlines())
        self.assertEqual(result["revision"], "a" * 40)
        self.assertEqual(result["run"], "81")
        return result["build"]

    def test_exact_snapshot_can_be_reused(self):
        self.assertEqual(self.resolve(), "73")

    def review(self, submit="false", items=1, ready=True, screens=None, primary="en-US", version="2026.1.2",
               draft_version="789"):
        self.env.update(SUBMIT=submit, EXPECTED_BUILD="73")
        if screens is None:
            screens = {"APP_DESKTOP": "COMPLETE"}
        def request(req, timeout):
            url = urlsplit(req.full_url)
            self.assertEqual(url.hostname, "api.appstoreconnect.apple.com")
            claims = jwt.decode(req.get_header("Authorization")[7:], self.key.public_key(),
                                algorithms=["ES256"], audience="appstoreconnect-v1")
            self.assertEqual(claims["scope"], [req.get_method() + " " + url.path + ("?" + url.query if url.query else "")])
            self.requests.append(req.get_method())
            if url.path == "/v1/apps":
                return self.request(req, timeout)
            if url.path == "/v1/apps/42":
                data = {"attributes": {"primaryLocale": primary}}
            elif url.path == "/v1/apps/42/appStoreVersions":
                params = parse_qs(url.query)
                self.assertEqual(params["filter[platform]"], [self.env["PLATFORM"]])
                self.assertEqual(params["filter[versionString]"], ["2026.1.2"])
                data = [{"id": "789", "attributes": {"platform": self.env["PLATFORM"], "versionString": version}}]
            elif url.path == "/v1/appStoreVersions/789/appStoreVersionLocalizations":
                data = [{"id": "en", "attributes": {"locale": "en-US"}}]
            elif url.path == "/v1/appStoreVersionLocalizations/en/appScreenshotSets":
                data = [{"id": kind, "attributes": {"screenshotDisplayType": kind}} for kind in screens]
            elif url.path.startswith("/v1/appScreenshotSets/"):
                self.assertTrue(url.path.endswith("/appScreenshots"))
                data = [{"attributes": {"assetDeliveryState": {"state": screens[url.path.split("/")[3]]}}}]
            elif url.path == "/v1/reviewSubmissions":
                self.assertEqual(parse_qs(url.query)["filter[app]"], ["42"])
                data = [{"id": "456", "attributes": {"state": "READY_FOR_REVIEW"}}] if ready else []
            elif url.path == "/v1/reviewSubmissions/456/items":
                data = [{"relationships": {"appStoreVersion": {"data": {"id": draft_version}}}}] * items
            elif url.path == "/v1/appStoreVersions/789/build":
                data = {"attributes": self.build}
            else:
                self.assertEqual((req.get_method(), url.path), ("PATCH", "/v1/reviewSubmissions/456"))
                self.assertEqual(json.loads(req.data), {"data": {"type": "reviewSubmissions", "id": "456",
                                                                "attributes": {"submitted": True}}})
                data = {"id": "456", "attributes": {"state": "WAITING_FOR_REVIEW"}}
            return BytesIO(json.dumps({"data": data}).encode())

        with patch.dict(os.environ, self.env, clear=True), patch("urllib.request.urlopen", request), redirect_stdout(self.output):
            runpy.run_path(str(SCRIPT.with_name("review.py")), run_name="__main__")

    def test_only_explicit_review_of_the_prepared_build_sends_one_patch(self):
        self.review()
        self.assertNotIn("PATCH", self.requests)
        self.review("true")
        self.assertEqual(self.requests.count("PATCH"), 1)

    def test_preview_finds_missing_images_before_a_review_draft_exists(self):
        for options, message in ((dict(screens={}), "Mac"), (dict(primary="de-DE"), "de-DE"),
                                 (dict(version="2025.9.9"), "2026.1.2")):
            with self.subTest(options=options), self.assertRaisesRegex(SystemExit, message):
                self.review(ready=False, **options)
        self.assertNotIn("PATCH", self.requests)

    def test_universal_ios_review_needs_processed_images_for_both_families(self):
        self.env["PLATFORM"] = "IOS"
        screens = {"APP_IPHONE_67": "COMPLETE", "APP_IPAD_PRO_3GEN_129": "FAILED"}
        with self.assertRaisesRegex(SystemExit, "iPad"):
            self.review("true", screens=screens)
        self.assertNotIn("PATCH", self.requests)
        screens["APP_IPAD_PRO_3GEN_129"] = "COMPLETE"
        self.review(screens=screens)
        self.review(screens={"APP_IPHONE_65": "COMPLETE", "APP_IPAD_PRO_3GEN_129": "COMPLETE"})
        self.assertIn("App Privacy", self.output.getvalue())
        self.assertNotIn("PATCH", self.requests)

    def test_optional_ios_screenshots_cannot_replace_the_required_large_displays(self):
        self.env["PLATFORM"] = "IOS"
        for phone, tablet, missing in (("APP_IPHONE_61", "APP_IPAD_PRO_3GEN_129", "iPhone"),
                                       ("APP_IPHONE_67", "APP_IPAD_PRO_3GEN_11", "iPad")):
            with self.subTest(missing=missing), self.assertRaisesRegex(SystemExit, missing):
                self.review("true", screens={phone: "COMPLETE", tablet: "COMPLETE"})
        self.assertNotIn("PATCH", self.requests)

    def test_no_batch_submission_replay_or_compliance_guess(self):
        for case in (dict(items=2), dict(ready=False), dict(draft_version="another")):
            with self.assertRaises(SystemExit):
                self.review("true", **case)
        for change in (dict(version="74"), dict(expired=True), dict(usesNonExemptEncryption=None),
                       dict(processingState="PROCESSING"), dict(buildAudienceType="INTERNAL_ONLY")):
            with patch.dict(self.build, change), self.assertRaises(SystemExit):
                self.review("true")
        self.assertNotIn("PATCH", self.requests)

    def test_manual_retry_uses_the_published_commit_and_reuses_the_original_upload(self):
        self.env.update(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main", GITHUB_SHA="b"*40)
        self.build["version"] = "81"
        self.assertEqual(self.resolve(), "81")

    def test_one_blocked_platform_does_not_block_the_other(self):
        self.mobile_builds = [{"id": "456", "attributes": dict(self.build, processingState="PROCESSING")}]
        self.assertEqual(self.resolve(), "73")
        self.env["PLATFORM"] = "IOS"
        with self.assertRaisesRegex(SystemExit, "IOS build 73 is still processing"):
            self.resolve()

    def test_reject_untrusted_release_before_contacting_apple(self):
        for record, change in [(self.release, dict(prerelease=True)), (self.release, dict(target_commitish="d"*40)),
                               (self.release, dict(author={"login": "unknown"})), (self.publisher, dict(head_branch="dev")),
                               (self.job, dict(name="preflight")), (self.job, dict(conclusion="failure")),
                               (self.env, dict(GITHUB_REF="refs/heads/dev")), (self.env, dict(GITHUB_SHA="f"*40))]:
            with self.subTest(change=change), patch.dict(record, change), self.assertRaises(SystemExit):
                self.resolve()
            self.assertNotIn("/v1/apps", self.requests)

    def test_retry_reuses_only_an_exact_retained_package_from_the_published_tag(self):
        self.env.update(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main", GITHUB_SHA="b"*40)
        self.mac_builds.clear()
        source = dict(self.run_info, path=".github/workflows/distribution.yml", event="release",
                      head_branch="2026.1.2", id=82, conclusion="failure")
        package = dict(name="app-store-package", expired=False, size_in_bytes=100)
        self.deliveries = [source]
        self.artifacts = [package]
        for record, change in [(source, dict(head_sha="c"*40)), (source, dict(event="pull_request")),
                               (source, dict(head_branch="other")), (package, dict(expired=True)),
                               (package, dict(name="ios-app-store-package")), (package, dict(size_in_bytes=0))]:
            with self.subTest(change=change), patch.dict(record, change):
                self.resolve()
                self.assertNotIn("source=82", self.output.getvalue())
        self.resolve()
        self.assertIn("source=82", self.output.getvalue())

    def test_a_retried_upload_checks_its_own_number_even_without_a_release(self):
        self.env.update(RECHECK_BUILD="81", GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/main")
        self.build["version"] = "81"
        self.assertEqual(self.resolve(), "81")
        self.assertEqual(self.requests, ["/v1/apps", "/v1/builds"])
        self.build["processingState"] = "PROCESSING"
        with self.assertRaisesRegex(SystemExit, "still processing"):
            self.resolve()

    def test_event_during_publication_can_read_the_live_release(self):
        self.job.update(status="in_progress", conclusion=None, completed_at=None)
        self.assertEqual(self.resolve(), "73")

    def test_never_try_to_replace_an_unusable_existing_release_build(self):
        for change in (dict(processingState="INVALID"), dict(expired=True), dict(buildAudienceType="INTERNAL_ONLY")):
            with self.subTest(change=change), patch.dict(self.build, version="81", **change):
                with self.assertRaisesRegex(SystemExit, "already exists"):
                    self.resolve()

    def test_an_unpinned_workflow_does_not_authorize_an_upload(self):
        self.publisher["referenced_workflows"] = [{"path": "YunaBraska/YunaBraska/.github/workflows/wc_app_delivery.yml@main"}]
        with self.assertRaises(SystemExit):
            self.resolve()

    def test_no_build_for_this_version_requires_a_package(self):
        self.mac_builds.clear()
        self.assertEqual(self.resolve(), "")

    def test_another_snapshot_does_not_block_a_usable_build_on_the_same_platform(self):
        self.runs.append(dict(self.run_info, id=100))
        newer = dict(self.build, version="100", usesNonExemptEncryption=None)
        self.mac_builds.insert(0, {"id": "124", "attributes": newer})
        self.assertEqual(self.resolve(), "73")
        newer["usesNonExemptEncryption"] = False
        self.assertEqual(self.resolve(), "100")

    def test_unknown_source_is_never_an_apple_candidate(self):
        for change in (dict(head_sha="c" * 40), dict(head_branch="dev"), dict(conclusion="failure"),
                       dict(event="pull_request"), dict(referenced_workflows=[])):
            with self.subTest(change=change), patch.dict(self.run_info, change):
                self.assertEqual(self.resolve(), "")

    def test_only_the_valid_store_build_matches(self):
        for change in (dict(expired=True), dict(version="74"), dict(buildAudienceType="INTERNAL_ONLY"),
                       dict(processingState="INVALID"), dict(processingState="FAILED")):
            with self.subTest(change=change), patch.dict(self.build, change):
                self.assertEqual(self.resolve(), "")

    def test_unresolved_processing_or_compliance_does_not_trigger_a_duplicate(self):
        for change, reason in ((dict(processingState="PROCESSING"), "is still processing"),
                               (dict(usesNonExemptEncryption=None), "needs an export compliance answer")):
            with self.subTest(change=change), patch.dict(self.build, change):
                with self.assertRaisesRegex(SystemExit, "MAC_OS build 73 " + reason):
                    self.resolve()
                self.assertEqual(self.output.getvalue(), "")

    def test_service_failure_does_not_authorize_an_upload(self):
        for host, service in (("api.github.com", "GitHub"), ("api.appstoreconnect.apple.com", "App Store Connect")):
            error = HTTPError(f"https://{host}/private", 403, "denied", {}, None)
            with self.subTest(host=host), patch.object(self, "request", side_effect=error):
                with self.assertRaisesRegex(SystemExit, f"{service} HTTP 403") as failure:
                    self.resolve()
                self.assertNotIn("private", str(failure.exception))
                self.assertEqual(self.output.getvalue(), "")
