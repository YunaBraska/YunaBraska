"""Reuse only the shared snapshot workflow's run-ID build for the release commit."""
import json
import os
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import jwt


def get(url, token, params):
    request = Request(url + "?" + urlencode(params), headers={"Authorization": "Bearer " + token})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def candidate(env):
    runs = get(f"https://api.github.com/repos/{env['GITHUB_REPOSITORY']}/actions/workflows/build-merge.yml/runs",
               env["GH_TOKEN"], {"branch": "main", "head_sha": env["GITHUB_SHA"], "status": "success", "per_page": 100})
    numbers = {str(run["id"]) for run in runs["workflow_runs"]
               if run["head_sha"] == env["GITHUB_SHA"] and run["head_branch"] == "main"
               and run["event"] in ("push", "workflow_dispatch") and run["conclusion"] == "success"
               and run["path"] == ".github/workflows/build-merge.yml"
               and any(w["path"].startswith("YunaBraska/YunaBraska/.github/workflows/wc_apple_testflight.yml@")
                       for w in run.get("referenced_workflows", []))}
    if not numbers:
        return ""

    now = int(time.time())
    token = jwt.encode({"iss": env["API_ISSUER"], "iat": now, "exp": now + 300, "aud": "appstoreconnect-v1",
                        "scope": ["GET /v1/apps", "GET /v1/builds"]},
                       env["API_PRIVATE_KEY"], algorithm="ES256", headers={"kid": env["API_KEY"]})
    root = "https://api.appstoreconnect.apple.com/v1/"
    bundle = env["BUNDLE_ID"]
    apps = get(root + "apps", token, {"filter[bundleId]": bundle, "fields[apps]": "bundleId"})["data"]
    if len(apps) != 1 or apps[0]["attributes"]["bundleId"] != bundle:
        raise SystemExit("Cannot verify the intended App Store Connect app.")
    builds = get(root + "builds", token, {
        "filter[app]": apps[0]["id"], "filter[version]": ",".join(sorted(numbers)),
        "filter[preReleaseVersion.version]": env["VERSION"], "filter[preReleaseVersion.platform]": "MAC_OS",
        "fields[builds]": "version,processingState,buildAudienceType,expired,usesNonExemptEncryption",
    })["data"]
    matches = []
    pending = False
    for build in builds:
        info = build["attributes"]
        if info["version"] not in numbers or info["expired"] is not False or info["buildAudienceType"] != "APP_STORE_ELIGIBLE":
            continue
        if info["processingState"] == "PROCESSING":
            pending = True
        elif info["processingState"] == "VALID":
            if info.get("usesNonExemptEncryption") is None:
                pending = True
            else:
                matches.append(info["version"])
    if not matches and pending:
        raise SystemExit("Matching build is processing or missing export compliance. Check Apple before retrying.")
    return max(matches, key=int, default="")


if __name__ == "__main__":
    try:
        print("build=" + candidate(os.environ))
    except (URLError, TimeoutError, ValueError, KeyError) as error:
        raise SystemExit(f"Cannot verify prior delivery ({type(error).__name__}). No new upload attempted.") from None
