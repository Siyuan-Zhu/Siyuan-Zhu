"""The owner's one command for the cloud clock: deploy/cloud-clock/setup.sh and the reader of its plan. Stand-ins only."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile

FOLDER = Path(__file__).resolve().parents[1] / "deploy" / "cloud-clock"
MAIN_TF = (FOLDER / "terraform/main.tf").read_text("utf-8")
spec = importlib.util.spec_from_file_location("cloud_clock_check_plan", FOLDER / "check_plan.py")
check_plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_plan)

OLD = {"google.subject": "assertion.sub", "attribute.actor": "assertion.actor"}
NEW = {**OLD, check_plan.ADDED: "assertion.repository"}
GOOD = {"resource_changes": [
    {"address": check_plan.PROVIDER, "change": {"actions": ["update"], "before": {"disabled": False, "attribute_mapping": OLD},
                                                "after": {"disabled": False, "attribute_mapping": NEW}, "after_unknown": {}}},
    {"address": "google_cloud_run_v2_job.clock", "change": {"actions": ["create"], "before": None, "after": {}}},
    {"address": "data.google_project.this", "change": {"actions": ["read"], "before": None, "after": {}}}]}


def changed(edit):
    plan = copy.deepcopy(GOOD)
    edit(plan["resource_changes"])
    return plan


def test_the_expected_plan_and_a_second_run_pass():
    assert check_plan.faults(GOOD) == []
    assert check_plan.faults(changed(lambda items: items[0]["change"].update(actions=["no-op"]))) == []


def test_a_delete_a_replace_or_a_change_of_anything_else_stops():
    for actions in (["delete"], ["delete", "create"], ["create", "delete"], ["update"], ["forget"]):
        assert len(check_plan.faults(changed(lambda items: items[1]["change"].update(actions=actions)))) == 1


def test_the_provider_may_only_gain_its_one_attribute():
    def after(**values):
        return changed(lambda items: items[0]["change"]["after"].update(values))
    assert check_plan.faults(after(disabled=True))
    assert check_plan.faults(after(attribute_mapping={**NEW, "attribute.actor": "assertion.sub"}))
    assert check_plan.faults(after(attribute_mapping={check_plan.ADDED: "x", "google.subject": "assertion.sub"}))
    assert check_plan.faults(after(attribute_mapping={**NEW, "attribute.more": "x"}))
    assert check_plan.faults(changed(lambda items: items[0]["change"].update(actions=["create"])))
    assert check_plan.faults(changed(lambda items: items[0]["change"].update(after_unknown={"attribute_mapping": True})))
    assert check_plan.faults(changed(lambda items: items.pop(0)))


def test_the_look_job_may_get_a_new_image_and_nothing_else():
    def job(image, seconds="1800s"):
        return {"name": "site-look", "etag": image, "template": [{"template": [{"timeout": seconds, "containers": [{"image": image, "env": []}]}]}]}

    def plan(name, after):
        return changed(lambda items: items.append({"address": name, "change": {"actions": ["update"], "before": job("a"), "after": after, "after_unknown": {"etag": True}}}))
    assert check_plan.faults(plan(check_plan.LOOK, job("b"))) == [] and check_plan.faults(plan("google_cloud_run_v2_job.engine", job("b"))) == []
    assert check_plan.faults(plan(check_plan.LOOK, job("b", "60s"))) and check_plan.faults(plan("google_cloud_run_v2_job.clock", job("b")))


def test_a_plan_that_cannot_be_read_stops():
    assert check_plan.main("not json") == 1 and check_plan.main("[]") == 1 and check_plan.main('{"resource_changes": [{}]}') == 1


def test_the_late_start_may_set_its_variable_and_the_state_is_not_on_one_computer():
    assert "roles/run.jobsExecutorWithOverrides" in MAIN_TF and '"roles/run.invoker"' not in MAIN_TF
    assert 'backend "gcs"' in MAIN_TF and 'required_version = ">= 1.6.0"' in MAIN_TF


STAND_IN = """#!/usr/bin/env python3
import os, sys
from pathlib import Path
name, words = Path(sys.argv[0]).name, " ".join(sys.argv[1:])
with open(os.environ["CALLS"], "a") as calls:
    calls.write(name + " " + words + chr(10))
if words == "version":
    print(os.environ["TERRAFORM_SAYS"])
elif "value(projectNumber)" in words:
    print("1234")
elif words.startswith("secrets versions describe"):
    print(os.environ["SECRET_STATE"])
elif words.startswith("secrets describe"):
    sys.exit(1)
elif words.startswith("builds submit"):
    with open(os.environ["CALLS"], "a") as calls:
        calls.write("built from " + " ".join(sorted(path.name for path in Path(sys.argv[3]).iterdir())) + chr(10))
    sys.exit(os.environ["BUILD"] == "refused")
elif words.startswith("artifacts docker images describe") and "value(" not in words:
    sys.exit(1)
elif "value(image_summary.digest)" in words:
    print("sha256:abc")
elif words.startswith("show"):
    print(Path(os.environ["PLAN_JSON"]).read_text())
"""


def run(answer="yes\n", secret="ENABLED", plan=GOOD, terraform="Terraform v1.9.8", build="made"):
    """Runs setup.sh with stand-ins for gcloud and terraform; gives its exit code, its words and the calls it made."""
    with tempfile.TemporaryDirectory() as made:
        folder = Path(made)
        for name in ("gcloud", "terraform"):
            (folder / name).write_text(STAND_IN)
            (folder / name).chmod(0o755)
        (folder / "plan.json").write_text(json.dumps(plan))
        done = subprocess.run(["bash", str(FOLDER / "setup.sh")], input=answer, capture_output=True, text=True, cwd=folder,
                              env={"PATH": f"{folder}:{os.environ['PATH']}", "HOME": made, "CALLS": str(folder / "calls"), "SECRET_STATE": secret,
                                   "TERRAFORM_SAYS": terraform, "BUILD": build,
                                   "PLAN_JSON": str(folder / "plan.json")})
        return done.returncode, done.stdout + done.stderr, (folder / "calls").read_text()


def test_a_typed_yes_applies_the_plan_that_was_shown():
    code, words, calls = run()
    assert code == 0, words
    assert calls.count("terraform apply") == 1 and "-auto-approve" not in calls
    assert "clock_image=us-central1-docker.pkg.dev/git-readme-features/zeitgeist-runtime/zeitgeist-clock@sha256:abc" in calls
    assert "built from Dockerfile clock.py requirements.txt" in calls and "built from Dockerfile look.py" in calls
    assert "look_image=us-central1-docker.pkg.dev/git-readme-features/zeitgeist-runtime/site-look@sha256:abc" in calls


def test_the_engines_image_and_its_empty_key_places_come_with_the_yes_and_no_value_does():
    _, _, calls = run()
    assert "built from Dockerfile requirements-ci.lock requirements.txt start.py" in calls and "engine_image=us-central1-docker.pkg.dev/" in calls
    made = [line for line in calls.splitlines() if "secrets create" in line]
    assert [line.split()[3] for line in made] == ["engine-gemini", "engine-bfl", "engine-unsplash", "engine-apify"]
    assert calls.index("secrets create") < calls.index("terraform apply") and "secrets versions add" not in calls and "--data-file" not in calls
    assert "secrets create" not in run(answer="no\n")[2]


def test_the_clocks_image_keeps_its_name_so_a_second_run_leaves_the_clock_alone():
    """Its tag is made from its own three files, in this order, as in the first version of the script."""
    words = b"".join((FOLDER / name).read_bytes() for name in ("Dockerfile", "clock.py", "requirements.txt"))
    assert "zeitgeist-clock:" + hashlib.sha256(words).hexdigest()[:12] in run()[2]


def test_nothing_is_applied_without_the_yes():
    for answer in ("no\n", "\n", "y\n", ""):
        code, _, calls = run(answer=answer)
        assert code != 0 and "terraform apply" not in calls


def test_nothing_is_applied_when_the_plan_is_another_one():
    code, words, calls = run(plan=changed(lambda items: items[1]["change"].update(actions=["delete"])))
    assert code != 0 and "terraform apply" not in calls and "not the expected plan" in words


def test_it_stops_before_building_when_the_token_is_not_there_and_never_reads_it():
    for state in ("", "DISABLED", "DESTROYED"):
        code, words, calls = run(secret=state)
        assert code != 0 and "web form" in words and "builds submit" not in calls and "terraform" not in calls
    assert "versions access" not in run()[2]


def test_a_stand_in_that_only_says_how_to_install_terraform_stops_before_anything_is_made():
    code, words, calls = run(terraform="To install terraform, run: sudo apt-get install terraform")
    assert code != 0 and "terraform is not installed here" in words and "builds submit" not in calls and "terraform init" not in calls


def test_a_refused_build_names_the_three_rights_and_gives_none_itself():
    code, words, calls = run(build="refused")
    assert code != 0 and "terraform plan" not in calls and "add-iam-policy-binding" not in calls
    for right in ("roles/storage.objectViewer", "roles/artifactregistry.writer", "roles/logging.logWriter"):
        assert f"serviceAccount:1234-compute@developer.gserviceaccount.com --role {right}" in words
