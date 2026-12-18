"""Require successful results for the jobs selected by the trusted scope workflow."""
import json
import os
import sys

needs = json.loads(os.environ["NEEDS"])
scope = needs.pop("scope")
if scope["result"] != "success":
    sys.exit("Change detection and language checks must succeed.")
required = set(json.loads(scope["outputs"]["required"]))
if not required.intersection({"build", "pages"}):
    sys.exit("No primary check selected.")
for name in sorted(required | needs.keys()):
    result = needs.get(name, {}).get("result", "missing")
    if result != "success" and not (result == "skipped" and name not in required):
        sys.exit(f"Check {name}: {result}")
print("Verified:", ", ".join(sorted(required)))
