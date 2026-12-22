"""Read a Terraform plan as JSON and say whether it is the one this folder is meant to make.

  terraform show -json plan.out | python3 check_plan.py

Exit 0: only new things are made, and the existing GitHub provider gains one attribute at most. Exit 1: the plan would delete,
replace or otherwise change something, and each such thing is printed by its name. Values are never printed.
"""

import json
import sys

PROVIDER = "google_iam_workload_identity_pool_provider.github"
ADDED = "attribute.repository_environment"
HARMLESS = (["no-op"], ["read"], ["create"])


def faults(plan):
    """What the plan would do that it must not, one line each."""
    found, provider_seen = [], False
    for item in plan.get("resource_changes", []):
        name, change = item["address"], item["change"]
        actions = change["actions"]
        if name == PROVIDER:
            provider_seen = True
            if actions == ["no-op"]:
                continue
            if actions != ["update"]:
                found.append(f"{name}: would {' and '.join(actions)}, and it exists already")
                continue
            before, after = change["before"] or {}, change["after"] or {}
            other = sorted(key for key in set(before) | set(after) if key != "attribute_mapping" and before.get(key) != after.get(key))
            if other or change.get("after_unknown", {}).get("attribute_mapping"):
                found.append(f"{name}: would change {', '.join(other) or 'its attributes in a way that is not known yet'}")
            old, new = dict(before.get("attribute_mapping") or {}), dict(after.get("attribute_mapping") or {})
            new.pop(ADDED, None)
            old.pop(ADDED, None)
            if old != new:
                found.append(f"{name}: would change an attribute that other workflows use")
        elif actions not in HARMLESS:
            found.append(f"{name}: would {' and '.join(actions)}")
    if not provider_seen:
        found.append(f"{PROVIDER}: is not in the plan")
    return found


def main(text):
    try:
        found = faults(json.loads(text))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        found = [f"the plan could not be read ({type(error).__name__})"]
    for line in found:
        print("stop: " + line)
    if not found:
        print("ok: the plan only makes new things, and the GitHub provider keeps all it had")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin.read()))
