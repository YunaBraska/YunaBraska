"""One calendar date per app delivery. A job may finish after UTC midnight."""
from datetime import date, datetime, timezone
from os import environ
from changes import latest_release, product_changed
import json
import subprocess
import sys


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def eligible(request, version):
    if request not in ("auto", "force") or len(sys.argv) != 1:
        sys.exit("A release requires today's automatic version and an auto or force request.")
    branch = environ["DEFAULT_BRANCH"]
    if not branch or environ["GITHUB_REF"] != "refs/heads/" + branch:
        return False
    if (run("git", "rev-parse", "HEAD") != environ["GITHUB_SHA"]
            or run("git", "rev-parse", "--is-shallow-repository") != "false"):
        sys.exit("Release requires the exact event commit and full history.")
    if run("git", "tag", "--list", version, "v" + version):
        return False
    if request == "auto" and not product_changed(latest_release(environ["GITHUB_REPOSITORY"])):
        return False
    repo = "repos/" + environ["GITHUB_REPOSITORY"]
    releases = run("gh", "api", repo + "/releases?per_page=100", "--paginate", "--jq", ".[].tag_name")
    refs = run("gh", "api", repo + "/git/matching-refs/tags/" + version, "--jq", ".[].ref")
    return version not in releases.splitlines() and "refs/tags/" + version not in refs.splitlines()


def verified_run(day, workflow):
    """Only reuse GitHub's verification result. Never download or sign PR files."""
    repo = environ["GITHUB_REPOSITORY"]
    tree = environ["SNAPSHOT_TREE"]
    if (environ["GITHUB_EVENT_NAME"] != "push" or environ["GITHUB_REF"] != "refs/heads/" + environ["DEFAULT_BRANCH"]
            or not tree or not environ["PARENT_SHA"]):
        return

    def api(path):
        return json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/{path}"], timeout=12))

    runs = api("actions/workflows/build-pr.yml/runs?event=pull_request&status=success&per_page=20")
    for pr in runs["workflow_runs"]:
        # A retry can retain artifacts from a failed attempt.
        if (pr["event"] != "pull_request" or pr["status"] != "completed" or pr["conclusion"] != "success"
                or pr["run_attempt"] != 1
                or pr["path"] != ".github/workflows/build-pr.yml" or pr["head_repository"]["full_name"] != repo
                or pr["head_commit"]["tree_id"] != tree or pr["created_at"][:10] != day.isoformat()):
            continue
        refs = pr["referenced_workflows"]
        prefix = "YunaBraska/YunaBraska/.github/workflows/"
        paths = [w["path"].removeprefix(prefix) for w in refs if w["path"].startswith(prefix)]
        shared = {path.removesuffix("@" + workflow) for path in paths}
        if "wc_app_changes.yml" not in shared or any("@" in name for name in shared):
            continue
        # Native builds can check out GitHub's test merge instead of the PR head.
        local = {w["sha"] for w in refs if w["path"].startswith(repo + "/.github/workflows/")}
        if len(local) > 1 or (not local and "wc_swift_build_common.yml" not in shared):
            return
        for sha in local:
            merge = api(f"git/commits/{sha}")
            if (merge["tree"]["sha"] != tree or
                    [p["sha"] for p in merge["parents"]] != [environ["PARENT_SHA"], pr["head_sha"]]):
                return
        prefix = f"actions/runs/{int(pr['id'])}"
        jobs = api(prefix + "/jobs?per_page=100")["jobs"]
        if not any(job["name"] == "CI" and job["conclusion"] == "success" for job in jobs):
            return
        files = api(prefix + "/artifacts?per_page=100")
        names = {f["name"] for f in files["artifacts"] if f["expired"] is False and f["size_in_bytes"] > 0}
        if len(names) != files["total_count"]:
            return
        # A site preview or test report alone is not a desktop build.
        required = {
            "wc_swift_build_common.yml": {"build-workspace"},
            "wc_cpp_macos_build.yml": {"release-macos-ARM64", "release-macos-X64"},
            "wc_cpp_linux_build.yml": {"release-linux-ARM64", "release-linux-X64"},
            "wc_cpp_windows_build.yml": {"release-windows-x86_64"},
        }
        if any(not packages <= names for worker, packages in required.items() if worker in shared):
            return
        if not ("wc_swift_build_common.yml" in shared or "wc_cpp_macos_build.yml" in shared or
                any(name.endswith("-native-candidates-" + sha) for sha in local for name in names)):
            return
        return int(pr["id"])


today = datetime.now(timezone.utc).date()
try:
    chosen = today if len(sys.argv) == 1 else date(*map(int, sys.argv[1].split(".")))
    version = f"{chosen.year}.{chosen.month}.{chosen.day}"
    if chosen > today or chosen.year < 1000 or sys.argv[1:] not in ([], [version]):
        raise ValueError
except (ValueError, TypeError, OverflowError):
    print("Expected a real UTC date in YYYY.M.D format, no later than today.", file=sys.stderr)
    sys.exit(2)

if request := environ.get("RELEASE_REQUEST"):
    print("release=" + str(eligible(request, version)).lower())
elif workflow := environ.get("SNAPSHOT_WORKFLOW"):
    try:
        verified = verified_run(chosen, workflow)
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, AttributeError) as error:
        print(f"::warning::Cannot confirm PR checks ({type(error).__name__}). Running full verification.", file=sys.stderr)
        verified = None
    with open(environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        if verified:
            print(f"verified_run={verified}")
            print(f"[Verified PR tests and preview packages](https://github.com/{environ['GITHUB_REPOSITORY']}/actions/runs/{verified})", file=summary)
        else:
            print("No matching PR evidence. Running full verification.", file=summary)
print(f"version={version}")
