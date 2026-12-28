"""Submit only an already prepared, single-version App Review draft."""
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from candidate import app_id, apple


def check_listing(env, app):
    platform, version = env["PLATFORM"], env["VERSION"]
    versions = apple(env, f"apps/{app}/appStoreVersions",
                     {"filter[platform]": platform, "filter[versionString]": version, "limit": 2})
    if (len(versions) != 1 or versions[0]["attributes"]["versionString"] != version
            or versions[0]["attributes"]["platform"] != platform):
        raise SystemExit(f"Expected one App Store version for {platform} {version}.")
    target = versions[0]["id"]
    primary = apple(env, f"apps/{app}", {"fields[apps]": "primaryLocale"})["attributes"]["primaryLocale"]
    locales = apple(env, f"appStoreVersions/{target}/appStoreVersionLocalizations", {"limit": 200})
    locale = next((item["id"] for item in locales if item["attributes"]["locale"] == primary), None)
    if not locale:
        raise SystemExit(f"Missing primary listing for {primary}.")
    # Apple's large iPhone sets substitute for each other. Smaller sets are optional.
    # https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications/
    missing = {"MAC_OS": {"Mac": {"APP_DESKTOP"}},
               "IOS": {"iPhone": {"APP_IPHONE_65", "APP_IPHONE_67"}, "iPad": {"APP_IPAD_PRO_3GEN_129"}}}[platform]
    for group in apple(env, f"appStoreVersionLocalizations/{locale}/appScreenshotSets", {"limit": 50}):
        display = group["attributes"]["screenshotDisplayType"]
        family = next((name for name, displays in missing.items() if display in displays), None)
        if family:
            shots = apple(env, f"appScreenshotSets/{group['id']}/appScreenshots")
            if any((shot["attributes"].get("assetDeliveryState") or {}).get("state") == "COMPLETE" for shot in shots):
                del missing[family]
    if missing:
        raise SystemExit(f"Missing processed {primary} screenshots: {', '.join(missing)}.")
    print(f"{platform} {version}: processed screenshots found for {primary}.")
    return target


def review(env):
    platform = env["PLATFORM"]
    app = app_id(env)
    print("Verify published App Privacy answers in App Store Connect. A privacy URL alone is not enough.")
    target = check_listing(env, app)
    drafts = apple(env, "reviewSubmissions", {"filter[app]": app, "filter[platform]": platform,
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
    if version["id"] != target:
        raise SystemExit("The draft is for another platform or version.")
    build = apple(env, f"appStoreVersions/{target}/build")
    if not build:
        raise SystemExit("Select a build in App Store Connect.")
    info = build["attributes"]
    if (info["expired"] is not False or info["processingState"] != "VALID" or
            info["buildAudienceType"] != "APP_STORE_ELIGIBLE" or info.get("usesNonExemptEncryption") is None):
        raise SystemExit("Build not eligible. Check processing, expiry and export compliance.")
    print(f'{env["BUNDLE_ID"]} {platform} {env["VERSION"]} build {info["version"]} matches the prepared draft.')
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
