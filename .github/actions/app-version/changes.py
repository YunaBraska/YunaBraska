"""Classify tracked changes for pull requests and stable releases."""
from fnmatch import fnmatchcase
import json
from os import environ
from pathlib import PurePosixPath
import re
import subprocess
import sys
import xml.etree.ElementTree as ET


def latest_release(repository):
    tag = subprocess.check_output([
        "gh", "release", "list", "--repo", repository, "--exclude-drafts", "--exclude-pre-releases",
        "--limit", "1", "--json", "tagName", "--jq", ".[0].tagName // empty"
    ], text=True).strip()
    if tag and not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.-]+)?", tag):
        sys.exit("Unexpected release tag. Check the last published version.")
    return tag


def changed_files(comparison):
    data = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", comparison, "--"])
    return [name.decode(errors="surrogateescape") for name in data.split(b"\0") if name]


def product_file(path):
    item = PurePosixPath(path.lower())
    if path == "docs/Page/_data/oauth.yml" or path.startswith("docs/third-party/"):
        return True
    ignored = {".github", ".mvn", "doc", "docs", "test", "tests", "spec", "specs", "example", "examples",
               "benchmark", "benchmarks", "fixtures", "integration", "androidtest", "testfixtures", "__tests__"}
    if (item.as_posix().startswith("src/main/") or "/src/main/" in item.as_posix()) and item.parts[0] not in ignored:
        return True
    if any(p in ignored or p.endswith(("tests", ".test", "testsupport", "coveragecheck", "repoaudit"))
           for p in item.parts[:-1]):
        return False
    if "resources" in item.parts[:-1]:
        return True
    if any(fnmatchcase(item.name, pattern) for pattern in
           ("*.test.*", "*.spec.*", "test-*", "jest.config.*", "discover*tests.cmake", "readme*", "*.md", "*.rst")):
        return False
    if item.parts[0] in {"scripts", "tools"} or path.startswith("native/tools/"):
        return (item.name.startswith(("package", "build_release", "merge-native", "prune_", "generate_spdx",
                                      "write-oauth", "install-native-ios-privacy", "ios-signing"))
                or item.name == "qt-version"  # Qt libraries ship inside the app.
                or item.suffix in {".plist", ".xcprivacy", ".entitlements", ".cmake", ".diff", ".patch"}
                or any("package-app" in part for part in item.parts))
    if "wrapper" in item.parts and "gradle" in item.parts:
        return False
    if item.name in {"mvnw", "mvnw.cmd", "gradlew", "gradlew.bat", "rust-toolchain.toml"}:
        return False
    if item.parent == PurePosixPath("."):
        return (item.name in {"action.yml", "action.yaml", "licenses.csv", "notice", "cmakelists.txt",
                              "package.swift", "package.resolved", "package.json", "package-lock.json", "pom.xml",
                              "cargo.toml", "cargo.lock", "gradle.properties", "libs.versions.toml", "tsconfig.json"}
                or item.name.startswith("dockerfile")
                or item.suffix in {".swift", ".ts", ".cpp", ".cs", ".csproj", ".gradle", ".kts", ".qml",
                                   ".java", ".kt", ".rs", ".h", ".hpp", ".c", ".mm", ".js", ".css", ".html",
                                   ".go", ".py", ".fsproj", ".vbproj"})
    return True


def shipping_manifest(path, ref):
    data = subprocess.check_output(["git", "show", f"{ref}:{path}"])
    if path.endswith("pom.xml"):
        root = ET.fromstring(data)
        # A property shared with production must still count, even when tests use it too.
        test_refs = set()
        for parent in root.iter():
            for child in list(parent):
                kind = child.tag.split("}")[-1]
                if (kind == "dependency" and child.findtext("{*}scope") == "test" or
                        kind == "plugin" and child.findtext("{*}artifactId") in
                        {"maven-surefire-plugin", "maven-failsafe-plugin", "jacoco-maven-plugin"}):
                    test_refs.update(t.strip() for t in child.itertext() if t.strip().startswith("${"))
                    parent.remove(child)
        remaining = ET.tostring(root, encoding="unicode")
        for props in root.iterfind(".//{*}properties"):
            for prop in list(props):
                ref_name = "${" + prop.tag.split("}")[-1] + "}"
                if ref_name in test_refs and ref_name not in remaining:
                    props.remove(prop)
        return ET.canonicalize(ET.tostring(root), strip_text=True)
    manifest = json.loads(data)
    if "packages" in manifest and path.endswith("package-lock.json"):
        manifest["packages"] = {k: v for k, v in manifest["packages"].items() if not v.get("dev")}
        manifest["packages"].get("", {}).pop("devDependencies", None)
    manifest.pop("devDependencies", None)
    manifest.get("scripts", {}).pop("test", None)
    return manifest


def product_changed(tag):
    if not tag:
        return True
    base = f"refs/tags/{tag}"
    for path in changed_files(f"{base}..HEAD"):
        if not product_file(path):
            continue
        if PurePosixPath(path).name in {"pom.xml", "package.json", "package-lock.json"}:
            # Added and removed manifests are always significant.
            if all(subprocess.check_output(["git", "ls-tree", ref, "--", path]) for ref in (base, "HEAD")):
                if shipping_manifest(path, base) == shipping_manifest(path, "HEAD"):
                    continue
        return True
    return False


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
    if sys.argv[1] == "--latest":
        print(latest_release(sys.argv[2]))
    elif sys.argv[1] == "--release":
        print("true" if product_changed(sys.argv[2]) else "false")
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
