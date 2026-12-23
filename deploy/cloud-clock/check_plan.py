"""Read a Terraform plan as JSON and say whether it is the one this folder is meant to make.

  terraform show -json plan.out | python3 check_plan.py

Exit 0: only new things are made, the existing GitHub provider gains one attribute at most, and the jobs site-look, zeitgeist-engine and those of parts.tf get a new image at most. Exit 1: the plan would delete,
replace or otherwise change something, and each such thing is printed by its name. Values are never printed.
"""

import json
import sys

PROVIDER = "google_iam_workload_identity_pool_provider.github"
ADDED = "attribute.repository_environment"
LOOK = "google_cloud_run_v2_job.site_look"
NEW_IMAGE = (LOOK, *(f"google_cloud_run_v2_job.{name}" for name in ("engine", "music", "director", "page", "link")))
HARMLESS = (["no-op"], ["read"], ["create"])


def only_a_new_image(change):
    """Whether an update of a job changes nothing but its container's image. What Google fills in by itself is not known before."""
    def rest(state):
        state = json.loads(json.dumps(state or {}))
        state["template"][0]["template"][0]["containers"][0].pop("image")
        return {key: value for key, value in state.items() if not change.get("after_unknown", {}).get(key) is True}
    return rest(change["before"]) == rest(change["after"])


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
        elif name in NEW_IMAGE and actions == ["update"] and only_a_new_image(change):
            continue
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
        print("ok: the plan only makes new things or a new image of a job, and the GitHub provider keeps all it had")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin.read()))
