"""Require successful results for the jobs selected by the trusted scope workflow."""
import json
import os
import sys

needs = json.loads(os.environ["NEEDS"])
scope = needs.pop("scope")
if scope["result"] != "success":
    sys.exit("Change detection, language checks and site preview must succeed.")
required = set(json.loads(scope["outputs"]["required"]))
if "pages" in required:
    needs["pages"] = {"result": scope["outputs"].get("preview", "missing")}
if not required.intersection({"build", "pages"}):
    sys.exit("No primary check selected.")
for name in sorted(required | needs.keys()):
    result = needs.get(name, {}).get("result", "missing")
    if result != "success" and not (result == "skipped" and name not in required):
        sys.exit(f"Check {name}: {result}")
print("Verified:", ", ".join(sorted(required)))
