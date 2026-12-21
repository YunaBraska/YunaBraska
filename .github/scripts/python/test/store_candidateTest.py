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
                        VERSION="2026.1.2", IOS="false", PLATFORM="MAC_OS", API_KEY="test", API_ISSUER="test",
                        API_PRIVATE_KEY=self.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode())
        self.run_info = dict(id=73, event="push", head_sha=self.env["GITHUB_SHA"], head_branch="main",
                             conclusion="success", path=".github/workflows/build-merge.yml",
                             referenced_workflows=[{"path": "YunaBraska/YunaBraska/.github/workflows/wc_app_delivery.yml@" + "b" * 40}])
        self.build = dict(version="73", processingState="VALID", buildAudienceType="APP_STORE_ELIGIBLE",
                          expired=False, usesNonExemptEncryption=False)
        self.requests = []
        self.runs = [self.run_info]
        self.mac_builds = [{"id": "123", "attributes": self.build}]
        self.mobile_builds = []

    def request(self, req, timeout):
        self.assertEqual(req.get_method(), "GET")
        url = urlsplit(req.full_url)
        params = parse_qs(url.query)
        self.requests.append(url.path)
        if url.hostname == "api.github.com":
            self.assertEqual(req.get_header("Authorization"), "Bearer test")
            self.assertEqual(params["head_sha"], [self.env["GITHUB_SHA"]])
            self.assertEqual(url.path, "/repos/example/app/actions/workflows/build-merge.yml/runs")
            data = {"workflow_runs": self.runs}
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
                platform = "MAC_OS" if self.requests.count(url.path) == 1 else "IOS"
                for field, value in (("app", "42"), ("preReleaseVersion.platform", platform),
                                     ("preReleaseVersion.version", self.env["VERSION"])):
                    self.assertEqual(params[f"filter[{field}]"], [value])
                self.assertCountEqual(params["filter[version]"][0].split(","), [str(run["id"]) for run in self.runs])
                data = {"data": self.mac_builds if platform == "MAC_OS" else self.mobile_builds}
        return BytesIO(json.dumps(data).encode())

    def resolve(self):
        self.requests.clear()
        self.output = StringIO()
        with patch.dict(os.environ, self.env, clear=True), patch("urllib.request.urlopen", self.request), redirect_stdout(self.output):
            runpy.run_path(str(SCRIPT), run_name="__main__")
        return self.output.getvalue().strip()

    def test_exact_snapshot_can_be_reused(self):
        self.assertEqual(self.resolve(), "macos=73")

    def review(self, submit="false", items=1, ready=True):
        self.env.update(SUBMIT=submit, EXPECTED_BUILD="73")
        def request(req, timeout):
            url = urlsplit(req.full_url)
            self.assertEqual(url.hostname, "api.appstoreconnect.apple.com")
            claims = jwt.decode(req.get_header("Authorization")[7:], self.key.public_key(),
                                algorithms=["ES256"], audience="appstoreconnect-v1")
            self.assertEqual(claims["scope"], [req.get_method() + " " + url.path + ("?" + url.query if url.query else "")])
            self.requests.append(req.get_method())
            if url.path == "/v1/apps":
                return self.request(req, timeout)
            if url.path == "/v1/reviewSubmissions":
                self.assertEqual(parse_qs(url.query)["filter[app]"], ["42"])
                data = [{"id": "456", "attributes": {"state": "READY_FOR_REVIEW"}}] if ready else []
            elif url.path == "/v1/reviewSubmissions/456/items":
                data = [{"relationships": {"appStoreVersion": {"data": {"id": "789"}}}}] * items
            elif url.path == "/v1/appStoreVersions/789":
                data = {"attributes": {"versionString": "2026.1.2", "platform": "MAC_OS"}}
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

    def test_no_batch_submission_replay_or_compliance_guess(self):
        for case in (dict(items=2), dict(ready=False)):
            with self.assertRaises(SystemExit):
                self.review("true", **case)
        for change in (dict(version="74"), dict(expired=True), dict(usesNonExemptEncryption=None),
                       dict(processingState="PROCESSING"), dict(buildAudienceType="INTERNAL_ONLY")):
            with patch.dict(self.build, change), self.assertRaises(SystemExit):
                self.review("true")
        self.assertNotIn("PATCH", self.requests)

    def test_one_snapshot_lookup_but_independent_mac_and_mobile_candidates(self):
        self.env["IOS"] = "true"
        self.assertEqual(self.resolve(), "macos=73\nios=")
        self.assertEqual(self.requests, ["/repos/example/app/actions/workflows/build-merge.yml/runs",
                                         "/v1/apps", "/v1/builds", "/v1/builds"])
        self.mobile_builds = [{"id": "456", "attributes": dict(self.build)}]
        self.assertEqual(self.resolve(), "macos=73\nios=73")

    def test_report_all_blocked_platforms_before_any_output(self):
        self.env["IOS"] = "true"
        self.mobile_builds = [{"id": "456", "attributes": dict(self.build, processingState="PROCESSING")}]
        for answer in (False, None):
            with self.subTest(mac_export_answer=answer), patch.dict(self.build, usesNonExemptEncryption=answer):
                with self.assertRaisesRegex(SystemExit, "IOS build 73 is still processing") as error:
                    self.resolve()
                self.assertEqual("MAC_OS build 73 needs an export compliance answer" in str(error.exception), answer is None)
                self.assertEqual(self.output.getvalue(), "")

    def test_a_different_release_date_needs_a_new_package(self):
        self.env["VERSION"] = "2026.1.3"
        self.mac_builds.clear()
        self.assertEqual(self.resolve(), "macos=")

    def test_another_snapshot_does_not_block_a_usable_build_on_the_same_platform(self):
        self.runs.append(dict(self.run_info, id=100))
        newer = dict(self.build, version="100", usesNonExemptEncryption=None)
        self.mac_builds.insert(0, {"id": "124", "attributes": newer})
        self.assertEqual(self.resolve(), "macos=73")
        newer["usesNonExemptEncryption"] = False
        self.assertEqual(self.resolve(), "macos=100")

    def test_unknown_source_is_never_an_apple_candidate(self):
        for change in (dict(head_sha="c" * 40), dict(head_branch="dev"), dict(conclusion="failure"),
                       dict(event="pull_request"), dict(referenced_workflows=[])):
            with self.subTest(change=change), patch.dict(self.run_info, change):
                self.assertEqual(self.resolve(), "macos=")
        self.assertNotIn("/v1/apps", self.requests)

    def test_only_the_valid_store_build_matches(self):
        for change in (dict(expired=True), dict(version="74"), dict(buildAudienceType="INTERNAL_ONLY"),
                       dict(processingState="INVALID"), dict(processingState="FAILED")):
            with self.subTest(change=change), patch.dict(self.build, change):
                self.assertEqual(self.resolve(), "macos=")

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
