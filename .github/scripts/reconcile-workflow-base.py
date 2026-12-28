"""Update shared revisions and reconcile revision-only conflicts in a maintenance checkout."""
import os
import re
import subprocess
import sys
from pathlib import Path

PIN = re.compile(
    rb"(?m)^([ \t]*(?:-[ \t]+)?uses:[ \t]+YunaBraska/YunaBraska/\.github/"
    rb"(workflows/[\w.-]+\.ya?ml|actions/[\w.-]+(?:/[\w.-]+)*)@)([0-9a-f]{40})(?=[ \t]*(?:#|\r?$))"
)


def git(*args):
    return subprocess.check_output(["git", *args])


def dependencies(roots):
    """Follow local calls in the trusted checkout. Sub-actions share their parent's scripts."""
    paths = set()
    while roots:
        path = Path(".github", *roots.pop().split("/")[:2])
        if path in paths:
            continue
        paths.add(path)
        if path.parent == Path(".github/workflows") and path.is_file():
            roots.update(re.findall(r"\.github/(workflows/[\w.-]+\.ya?ml|(?:actions|scripts)/[\w.-]+|product-pages)",
                                    path.read_text()))
    return paths


def refresh(folder, revision):
    if not re.fullmatch("[0-9a-f]{40}", revision):
        sys.exit("Expected a full shared commit SHA")
    files = {p: p.read_bytes() for p in Path(folder).iterdir()
             if p.suffix in (".yml", ".yaml") and not p.is_symlink() and p.is_file()}
    pins = {}
    for data in files.values():
        for _, name, old in PIN.findall(data):
            pins.setdefault(old.decode(), set()).add(name.decode())
    # Advance the whole set together. Missing history must never hide an update.
    for old, roots in pins.items():
        if old == revision:
            continue
        comparison = subprocess.run(["git", "diff", "--quiet", old, revision, "--", *dependencies(roots)])
        if comparison.returncode == 0:
            continue
        for path, data in files.items():
            updated = PIN.sub(rb"\g<1>" + revision.encode(), data)
            if updated != data:
                path.write_bytes(updated)
        return


def main(base):
    if not subprocess.run(["git", "merge", "--no-edit", "--no-ff", base]).returncode:
        return 0
    files = list(filter(None, git("diff", "--name-only", "--diff-filter=U", "-z").split(b"\0")))
    if not files:
        return 1
    for raw in files:
        path = os.fsdecode(raw)
        stages = git("ls-files", "-u", "--", path).splitlines()
        if (not re.fullmatch(r"\.github/workflows/[\w.-]+\.ya?ml", path)
                or len(stages) != 3 or not all(s.startswith(b"100644 ") for s in stages)
                or PIN.sub(rb"\1PIN", git("show", ":1:" + path)) != PIN.sub(rb"\1PIN", git("show", ":2:" + path))):
            subprocess.run(["git", "merge", "--abort"], check=True)
            print(f"Manual resolution required for {path}", file=sys.stderr)
            return 1
    # Only the bot's revision differed. Use the complete default-branch workflow
    # and let the existing synchronizer apply the target revision afterwards.
    git("checkout", "--theirs", "--", *files)
    git("add", "--", *files)
    git("commit", "--no-edit")
    return 0


if __name__ == "__main__":
    if sys.argv[1] == "--pin":
        refresh(sys.argv[3], sys.argv[2])
    else:
        sys.exit(main(sys.argv[1]))
