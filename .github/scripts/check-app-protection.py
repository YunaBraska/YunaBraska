"""Verify the union of rulesets and classic branch protection, not just one source."""
import json
import sys

rules, branch = json.load(sys.stdin)
checks = branch["protection"]["required_status_checks"]["checks"]
required = {(item["context"], item.get("app_id")) for item in checks}
for rule in rules:
    if rule["type"] == "required_status_checks":
        for item in rule["parameters"]["required_status_checks"]:
            required.add((item["context"], item.get("integration_id")))

if required != {("CI", 15368)}:  # GitHub Actions
    sys.exit(f"Expected only the GitHub Actions CI check, found {required}")
