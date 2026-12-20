"""Submit only an already prepared, single-version App Review draft."""
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from candidate import app_id, apple


def review(env):
    platform = env["PLATFORM"]
    drafts = apple(env, "reviewSubmissions", {"filter[app]": app_id(env), "filter[platform]": platform,
                                               "filter[state]": "READY_FOR_REVIEW", "limit": 2})
    if len(drafts) != 1 or drafts[0]["attributes"]["state"] != "READY_FOR_REVIEW":
        raise SystemExit("Expected one prepared Apple review. Check existing submissions.")
    draft = drafts[0]["id"]
    items = apple(env, f"reviewSubmissions/{draft}/items", {"include": "appStoreVersion", "limit": 2})
    if len(items) != 1:
        raise SystemExit("Never submit an empty or mixed review.")
    version = items[0]["relationships"].get("appStoreVersion", {}).get("data")
    if not version:
        raise SystemExit("The review does not contain an app version.")
    path = "appStoreVersions/" + version["id"]
    data = apple(env, path)["attributes"]
    if data["versionString"] != env["VERSION"] or data["platform"] != platform:
        raise SystemExit("The draft is for another platform or version.")
    build = apple(env, path + "/build")
    if not build:
        raise SystemExit("Select a build in App Store Connect.")
    info = build["attributes"]
    if (info["expired"] is not False or info["processingState"] != "VALID" or
            info["buildAudienceType"] != "APP_STORE_ELIGIBLE" or info.get("usesNonExemptEncryption") is None):
        raise SystemExit("Build not eligible. Check processing, expiry and export compliance.")
    print(f'{env["BUNDLE_ID"]} {platform} {env["VERSION"]} build {info["version"]} ready for review.')
    if env.get("SUBMIT") != "true":
        return
    if not env["EXPECTED_BUILD"] or info["version"] != env["EXPECTED_BUILD"]:
        raise SystemExit("The selected build does not match the confirmed build.")
    payload = {"type": "reviewSubmissions", "id": draft, "attributes": {"submitted": True}}
    result = apple(env, "reviewSubmissions/" + draft, body=json.dumps({"data": payload}).encode())
    if result["id"] != draft or result["attributes"]["state"] not in ("WAITING_FOR_REVIEW", "IN_REVIEW", "COMPLETE"):
        raise SystemExit("Check submission status in App Store Connect before retrying.")
    print("Apple review:", result["attributes"]["state"])


if __name__ == "__main__":
    try:
        review(os.environ)
    except HTTPError as error:
        raise SystemExit(f"App Store Connect HTTP {error.code}. Check the submission before retrying.") from None
    except (URLError, TimeoutError, ValueError, KeyError) as error:
        raise SystemExit(f"Cannot confirm Apple review ({type(error).__name__}). Check Apple before retrying.") from None
