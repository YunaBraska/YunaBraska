"""Classify tracked changes once for app checks and automatic releases."""
from fnmatch import fnmatchcase
import json
from os import environ
from pathlib import PurePosixPath
import subprocess
import sys


def changed_files(comparison):
    data = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", comparison, "--"])
    return [name.decode(errors="surrogateescape") for name in data.split(b"\0") if name]


def product_file(path):
    item = PurePosixPath(path)
    if path == "docs/Page/_data/oauth.yml" or path.startswith("docs/third-party/"):
        return True
    ignored = {".github", "docs", "test", "tests", "spec", "specs", "example", "examples", "benchmark", "benchmarks"}
    if item.parent == PurePosixPath("scripts") and item.name.startswith("test-"):
        return False
    return (not any(part.lower() in ignored for part in item.parts[:-1])
            and not item.name.startswith(("README", "LICENSE"))
            and item.name not in {".editorconfig", ".gitignore"} and item.suffix.lower() != ".md")


def required_checks(paths):
    unknown = paths is None
    paths = paths or []
    pages = {"README.md", ".github/workflows/product-pages.yml"}
    site = {p for p in paths if p in pages or p.startswith(("docs/Page/", "docs/site/", "docs/app-store/"))}
    jobs = {"pages"} if site or unknown else set()
    if not site or set(paths) - site or any(product_file(p) for p in site):
        jobs.add("build")
    for line in environ.get("EXTRA_CHECKS", "").splitlines():
        if line.strip():
            name, *patterns = line.split()
            if not patterns:
                raise ValueError(f"No paths for {name}")
            if unknown or ("build" in jobs and any(fnmatchcase(p, pattern) for p in paths for pattern in patterns)):
                jobs.add(name)
    return sorted(jobs)


if __name__ == "__main__":
    if sys.argv[1] == "--release":
        print("true" if any(map(product_file, changed_files(sys.argv[2]))) else "false")
    else:
        try:
            files = changed_files(f"{sys.argv[1]}...{sys.argv[2]}")
        except subprocess.CalledProcessError:
            print("Unknown comparison. Require all checks.", file=sys.stderr)
            files = None
        checks = required_checks(files)
        if summary := environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as output:
                print("## 🔎 Scope · " + " + ".join(checks), file=output)
        print(json.dumps(checks, separators=(",", ":")))
