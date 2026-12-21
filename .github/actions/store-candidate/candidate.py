"""Reuse only the shared snapshot workflow's run-ID build for the release commit."""
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
import urllib.request

import jwt


def request_json(url, token, body=None):
    headers = {"Authorization": "Bearer " + token}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, headers=headers, data=body, method="PATCH" if body else "GET")
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def apple(env, resource, params=None, body=None):
    # Apple matches the query filters as well as the path against the token scope.
    path = f"/v1/{resource}" + ("?" + urlencode(params) if params else "")
    now = int(time.time())
    token = jwt.encode({"iss": env["API_ISSUER"], "iat": now, "exp": now + 300, "aud": "appstoreconnect-v1",
                        "scope": [("PATCH " if body else "GET ") + path]},
                       env["API_PRIVATE_KEY"], algorithm="ES256", headers={"kid": env["API_KEY"]})
    return request_json("https://api.appstoreconnect.apple.com" + path, token, body)["data"]


def app_id(env):
    bundle = env["BUNDLE_ID"]
    apps = apple(env, "apps", {"filter[bundleId]": bundle, "fields[apps]": "bundleId"})
    if len(apps) != 1 or apps[0]["attributes"]["bundleId"] != bundle:
        raise SystemExit("Cannot verify the intended App Store Connect app.")
    return apps[0]["id"]


def snapshots(env):
    query = urlencode({"branch": "main", "head_sha": env["GITHUB_SHA"], "status": "success", "per_page": 100})
    url = f"https://api.github.com/repos/{env['GITHUB_REPOSITORY']}/actions/workflows/build-merge.yml/runs?{query}"
    runs = request_json(url, env["GH_TOKEN"])
    return {str(run["id"]) for run in runs["workflow_runs"]
            if run["head_sha"] == env["GITHUB_SHA"] and run["head_branch"] == "main"
            and run["event"] in ("push", "workflow_dispatch") and run["conclusion"] == "success"
            and run["path"] == ".github/workflows/build-merge.yml"
            and any(w["path"].startswith("YunaBraska/YunaBraska/.github/workflows/wc_app_delivery.yml@")
                    for w in run.get("referenced_workflows", []))}


def candidate(env, platform, app, numbers):
    if not numbers:
        return "", []

    builds = apple(env, "builds", {
        "filter[app]": app, "filter[version]": ",".join(sorted(numbers)),
        "filter[preReleaseVersion.version]": env["VERSION"], "filter[preReleaseVersion.platform]": platform,
        "fields[builds]": "version,processingState,buildAudienceType,expired,usesNonExemptEncryption",
    })
    matches = []
    pending = []
    for build in builds:
        info = build["attributes"]
        if info["version"] not in numbers or info["expired"] is not False or info["buildAudienceType"] != "APP_STORE_ELIGIBLE":
            continue
        label = f"{platform} build {info['version']}"
        if info["processingState"] == "PROCESSING":
            pending.append(f"{label} is still processing. Wait for Apple to finish.")
        elif info["processingState"] == "VALID":
            if info.get("usesNonExemptEncryption") is not None:
                matches.append(info["version"])
            else:
                pending.append(f"{label} needs an export compliance answer in App Store Connect.")
    if matches:
        return max(matches, key=int), []
    return "", pending


if __name__ == "__main__":
    try:
        numbers = snapshots(os.environ)
        app = app_id(os.environ) if numbers else None
        macos, blockers = candidate(os.environ, "MAC_OS", app, numbers)
        ios = None
        if os.environ["IOS"] == "true":
            ios, mobile_blockers = candidate(os.environ, "IOS", app, numbers)
            blockers.extend(mobile_blockers)
        if blockers:
            raise SystemExit("\n".join(blockers))
        print("macos=" + macos)
        if ios is not None:
            print("ios=" + ios)
    except HTTPError as error:
        service = "GitHub" if error.url.startswith("https://api.github.com/") else "App Store Connect"
        raise SystemExit(f"Cannot verify prior delivery ({service} HTTP {error.code}). No new upload attempted.") from None
    except (URLError, TimeoutError, ValueError, KeyError) as error:
        raise SystemExit(f"Cannot verify prior delivery ({type(error).__name__}). No new upload attempted.") from None
