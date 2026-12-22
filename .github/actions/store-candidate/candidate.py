"""Resolve one Apple platform against the exact published revision and trusted main builds."""
import json
import os
import re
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


def github(env, resource):
    return request_json(f"https://api.github.com/repos/{env['GITHUB_REPOSITORY']}/{resource}", env["GH_TOKEN"])


def pinned(run):
    return any(re.fullmatch(r"YunaBraska/YunaBraska/\.github/workflows/wc_app_delivery\.yml@[a-f0-9]{40}", w["path"])
               for w in run.get("referenced_workflows", []))


def release_builds(env):
    version = env["VERSION"]
    release = github(env, "releases/latest")
    sha = release["target_commitish"]
    if (release["draft"] or release["prerelease"] or release["name"] != version or release["tag_name"] != version
            or release["author"]["login"] != "nanonative-release-publisher[bot]" or not re.fullmatch("[a-f0-9]{40}", sha)
            or github(env, f"git/ref/tags/{version}")["object"]["sha"] != sha):
        raise SystemExit("Expected the current stable release from the protected publisher and its original tag.")
    if not ((env["GITHUB_EVENT_NAME"] == "release" and env["GITHUB_REF"] == f"refs/tags/{version}" and env["GITHUB_SHA"] == sha)
            or (env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["GITHUB_REF"] == "refs/heads/main")):
        raise SystemExit("Only a published release or a retry on main may deliver this version.")

    def runs(workflow):
        result = github(env, f"actions/workflows/{workflow}/runs?branch=main&head_sha={sha}&per_page=100")
        for run in result["workflow_runs"]:
            if (run["head_sha"] == sha and run["head_branch"] == "main" and run["path"] == f".github/workflows/{workflow}"
                    and pinned(run)):
                yield run

    published = release["published_at"]
    publishers = [str(run["id"]) for run in runs("release.yml") if run["event"] == "workflow_dispatch"
                  for job in github(env, f"actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
                  if job["name"].endswith(" / release") and job["started_at"] and job["started_at"] <= published
                  and (job["conclusion"] == "success" and published <= job["completed_at"]
                       or job["conclusion"] is None and job["status"] == "in_progress")]
    if len(publishers) != 1:
        raise SystemExit("Expected one main publication for this tag. Verify the release run before retrying.")
    snapshots = {str(run["id"]) for run in runs("build-merge.yml")
                 if run["event"] in ("push", "workflow_dispatch") and run["conclusion"] == "success"}
    return sha, publishers[0], snapshots


def retained_package(env, sha):
    if env["GITHUB_EVENT_NAME"] != "workflow_dispatch":
        return ""
    name = "ios-app-store-package" if env["PLATFORM"] == "IOS" else "app-store-package"
    for run in github(env, f"actions/runs?event=release&head_sha={sha}&per_page=100")["workflow_runs"]:
        if (run["event"] == "release" and run["head_sha"] == sha and run["head_branch"] == env["VERSION"]
                and run["path"] == ".github/workflows/distribution.yml" and pinned(run)):
            files = github(env, f"actions/runs/{run['id']}/artifacts?name={name}")["artifacts"]
            if len(files) == 1 and files[0]["name"] == name and not files[0]["expired"] and files[0]["size_in_bytes"] > 0:
                return str(run["id"])
    return ""


def candidate(env, platform, app, numbers, run):
    builds = apple(env, "builds", {
        "filter[app]": app, "filter[version]": ",".join(sorted(numbers)),
        "filter[preReleaseVersion.version]": env["VERSION"], "filter[preReleaseVersion.platform]": platform,
        "fields[builds]": "version,processingState,buildAudienceType,expired,usesNonExemptEncryption",
    })
    matches = []
    pending = []
    for build in builds:
        info = build["attributes"]
        if info["version"] == run:
            pending.append(f"{platform} build {run} already exists. Inspect it before another upload.")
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
        retry = os.environ.get("RECHECK_BUILD")
        revision, run, snapshots = (os.environ["GITHUB_SHA"], retry, set()) if retry else release_builds(os.environ)
        build, blockers = candidate(os.environ, os.environ["PLATFORM"], app_id(os.environ), snapshots | {run}, run)
        if blockers:
            raise SystemExit("\n".join(blockers))
        source = "" if retry or build or os.environ.get("PREBUILT") == "true" else retained_package(os.environ, revision)
        print(f"revision={revision}\nrun={run}\nbuild={build}\nsource={source}")
    except HTTPError as error:
        service = "GitHub" if error.url.startswith("https://api.github.com/") else "App Store Connect"
        raise SystemExit(f"Cannot verify prior delivery ({service} HTTP {error.code}). No new upload attempted.") from None
    except (URLError, TimeoutError, ValueError, KeyError) as error:
        raise SystemExit(f"Cannot verify prior delivery ({type(error).__name__}). No new upload attempted.") from None
