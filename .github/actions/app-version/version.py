"""One calendar date per app delivery. A job may finish after UTC midnight."""
from datetime import date, datetime, timezone
from os import environ
from changes import changed_files, product_file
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
    if request == "auto":
        for tag in run("git", "tag", "--merged", "HEAD", "--sort=-creatordate").splitlines():
            try:
                day = date(*map(int, tag.split(".")))
            except (TypeError, ValueError, OverflowError):
                continue
            if day.year < 1000 or day > today or tag != f"{day.year}.{day.month}.{day.day}":
                continue
            if not any(map(product_file, changed_files(f"{tag}..HEAD"))):
                return False
            break
    repo = "repos/" + environ["GITHUB_REPOSITORY"]
    releases = run("gh", "api", repo + "/releases?per_page=100", "--paginate", "--jq", ".[].tag_name")
    refs = run("gh", "api", repo + "/git/matching-refs/tags/" + version, "--jq", ".[].ref")
    return version not in releases.splitlines() and "refs/tags/" + version not in refs.splitlines()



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
print(f"version={version}")
