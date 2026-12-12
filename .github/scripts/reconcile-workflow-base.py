"""Merge the current default branch into an isolated maintenance checkout without a force push."""
import os
import re
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["git", *args])


def main(base):
    if not subprocess.run(["git", "merge", "--no-edit", "--no-ff", base]).returncode:
        return 0
    files = list(filter(None, git("diff", "--name-only", "--diff-filter=U", "-z").split(b"\0")))
    if not files:
        return 1
    pin = re.compile(rb"(?m)^(\s*(?:-\s+)?uses:\s+YunaBraska/YunaBraska/\.github/(?:workflows/[\w.-]+\.ya?ml|actions/[\w.-]+)@)[0-9a-f]{40}(?=[ \t]*(?:#|$))")
    for raw in files:
        path = os.fsdecode(raw)
        stages = git("ls-files", "-u", "--", path).splitlines()
        if (not re.fullmatch(r"\.github/workflows/[\w.-]+\.ya?ml", path)
                or len(stages) != 3 or not all(s.startswith(b"100644 ") for s in stages)
                or pin.sub(rb"\1PIN", git("show", ":1:" + path)) != pin.sub(rb"\1PIN", git("show", ":2:" + path))):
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
    sys.exit(main(sys.argv[1]))
