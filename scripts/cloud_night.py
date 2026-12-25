#!/usr/bin/env python3
"""The night in Google Cloud: runs the steps of GitHub's nightly job as the workflow file of this checkout says them.

  cloud_night.py check      the readiness check: reads only, no paid call
  cloud_night.py night      the night's edition
  cloud_night.py rehearse   the same steps where scripts/prepare_cloud_rehearsal.py made the place ready, on the posts of the nights before instead of a
                            live read of Instagram; it fails when no edition came of it

There is one description of a night, .github/workflows/daily_zeitgeist.yml. This program reads the job's steps, their conditions and their switches from
it, so a change there holds in both places. It knows only the few forms that the file uses. With any other form it stops before the first step (exit 2)
and GitHub's own run, half an hour later, makes the edition.

The repository variables come in SWITCHES as JSON (deploy/engine/start.py), the four service keys from the owner's Secret Manager. A step sees only the
names that its own env lists. The job's account signs in to the store and to Secret Manager by itself (src/cloud_identity.py).

After the night's last step the repository variables go into a bucket, where the jobs of the music, the page and the link read them (scripts/cloud_parts.py).
With START_PARTS on, a night whose steps all ended well also starts the music, once.
"""
from __future__ import annotations

from datetime import datetime, timezone
import http.client
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import cloud_identity
from src.zeitgeist.intake import STORED_POSTS

WORKFLOW = ".github/workflows/daily_zeitgeist.yml"
JOBS = {"check": "profile-preflight", "night": "synthesize-pulse", "rehearse": "synthesize-pulse"}
PROJECT = "git-readme-features"
# The keys that a night needs, and the secrets of the owner's project that hold them (deploy/engine; scripts/copy_engine_keys.py puts them there).
KEYS = {"GEMINI_API_KEY": "engine-gemini", "BFL_API_KEY": "engine-bfl", "UNSPLASH_ACCESS_KEY": "engine-unsplash", "APIFY_TOKEN": "engine-apify"}
# Secrets that the file names and this job has none of: the sign-in is the job's own account, and the salt belongs to the votes.
WITHOUT = ("APIFY_API_TOKEN", "GCP_PROJECT_ID", "GOOGLE_CLOUD_PROJECT", "FIRESTORE_PROJECT_ID", "FIREBASE_SERVICE_ACCOUNT", "GOOGLE_APPLICATION_CREDENTIALS_JSON",
           "PULSE_VOTE_SALT")
MACHINE = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "CLOUD_RUN_JOB", "CLOUD_RUN_EXECUTION")
SECONDS = 14 * 60   # GitHub gives the job 15 minutes; the last steps need a little of them
LAST_STEPS = 60
# On: the edition's job starts the music, the page and the link here. Off: GitHub makes them. GitHub's page job reads this line (site_publish.yml, turn);
# with it on, it asks scripts/night_turn.py whether these parts are at work, because the clock at 4:20 starts it on every night.
START_PARTS = True
SWITCHES_BUCKET = f"{PROJECT}-night-switches"   # deploy/cloud-clock/terraform/parts.tf
MUSIC_JOB = f"projects/{PROJECT}/locations/us-east1/jobs/zeitgeist-music"


class Unknown(Exception):
    """The workflow file says something that this program doesn't know."""


def job_steps(text: str, job: str, more: frozenset = frozenset()) -> list[dict]:
    """The steps of one job: name, id, if, env and run or uses, as they stand in the file. more: other settings of a step that the caller knows."""
    found = re.search(rf"(?ms)^  {re.escape(job)}:\n(.*?)(?=^  \S|\Z)", text)
    if not found or "    steps:\n" not in found[1]:
        raise Unknown("the job is not there")
    steps = []
    for block in re.split(r"(?m)^      - ", found[1].split("    steps:\n", 1)[1])[1:]:
        lines = [line for line in ("        " + block).splitlines() if line.strip() and not line.lstrip().startswith("#")]
        step, at = {"env": {}}, 0
        while at < len(lines):
            named = re.fullmatch(r"        ([a-z-]+): ?(.*)", lines[at])
            if not named:
                raise Unknown("a line of a step")
            key, value, inner = named[1], named[2], []
            at += 1
            while at < len(lines) and lines[at].startswith("          "):
                inner.append(lines[at][10:])
                at += 1
            if key == "env":
                for line in inner:
                    pair = re.fullmatch(r"([A-Z][A-Z0-9_]*): (.*)", line)
                    if not pair:
                        raise Unknown("a line of a step's env")
                    step["env"][pair[1]] = pair[2]
            elif key == "run" and value == "|":
                step["run"] = "\n".join(inner) + "\n"
            elif key == "with":
                step["with"] = inner
            elif value and not inner:
                step[key] = value
            else:
                raise Unknown(f"the form of {key}")
        if set(step) - {"name", "id", "if", "env", "run", "uses", "with"} - more or ("run" in step) == ("uses" in step):
            raise Unknown("the kind of a step")
        if "{{" in step.get("run", ""):
            raise Unknown("a value inside a step's lines")
        steps.append(step)
    return steps


def value_of(text: str, names: dict[str, str]) -> str:
    """A value of the file: plain, quoted, or a chain like a || b || 'c' in GitHub's marks, of which the first part that isn't empty counts."""
    if plain := re.fullmatch(r"""(["'])([^"'{}]*)\1|([\w ./:-]+)""", text):
        return plain[2] if plain[1] else plain[3]
    asked = re.fullmatch(r"\{\{ (.+) \}\}", text[1:]) if text[:1] == chr(36) else None
    if not asked:
        raise Unknown("a value")
    for part in asked[1].split(" || "):
        if word := re.fullmatch(r"'([^']*)'", part):
            given = word[1]
        elif part in names:
            given = names[part]
        elif re.fullmatch(r"vars\.[A-Z][A-Z0-9_]*", part):
            given = ""       # a variable that nobody set
        else:
            raise Unknown("a name")
        if given:
            return given
    return ""


CONDITIONS = {None: lambda state: state["ok"], "always()": lambda state: True, "success()": lambda state: state["ok"],
              "failure() || cancelled()": lambda state: not state["ok"],
              "steps.digest.outputs.publish_required == 'true'": lambda state: state["ok"] and state["outputs"].get("digest", {}).get("publish_required") == "true"}


def outputs_in(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text("utf-8").splitlines() if "=" in line) if path.exists() else {}


def run_step(script: str, env: dict[str, str], seconds: float, lost=lambda: False) -> str:
    """success, failure, cancelled when the time is over, or lost when the caller says so meanwhile. As on GitHub, the first command that fails ends the step."""
    process = subprocess.Popen(["bash", "-e", "-c", script], cwd=ROOT, env=env, start_new_session=True)
    ends, ending = time.monotonic() + max(1, seconds), None
    while ending is None:
        try:
            return "success" if process.wait(timeout=max(0, min(2, ends - time.monotonic()))) == 0 else "failure"
        except subprocess.TimeoutExpired:
            ending = "lost" if lost() else "cancelled" if time.monotonic() >= ends else None
    try:   # the whole group: what the step started can go on after the step itself has ended
        os.killpg(process.pid, signal.SIGTERM)
        grace = time.monotonic() + 10
        while time.monotonic() < grace:
            process.poll()
            os.killpg(process.pid, 0)
            time.sleep(0.1)
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass   # nothing of it is left
    process.wait()
    return ending


def kept_paths(steps: list[dict]) -> list[str]:
    """What GitHub's job keeps of a night for a repair: the paths of its last step."""
    lines = steps[-1].get("with", [])
    if "path: |" not in lines:
        raise Unknown("the step that keeps the recovery files")
    return [line.strip() for line in lines[lines.index("path: |") + 1:]]


def keep(paths: list[str], name: str, bucket: str, opener=urllib.request.urlopen, token=cloud_identity.job_token) -> int:
    """The night's receipt and recovery files as one packed file into the private bucket. Returns how many went."""
    files = sorted({each for path in paths for found in ROOT.glob(path.rstrip("/")) for each in (found.rglob("*") if found.is_dir() else [found]) if each.is_file()})
    if files:
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as tar:
            for each in files:
                tar.add(each, each.relative_to(ROOT).as_posix())
        put(bucket, name, packed.getvalue(), "application/gzip", opener, token()[0], once=True)
    return len(files)


def put(bucket: str, name: str, data: bytes, kind: str, opener, token: str, *, once: bool, seconds: int = 60) -> None:
    """Puts one file into a bucket. once: Google answers 412 when a file of that name is there already."""
    address = f"https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o?uploadType=media{'&ifGenerationMatch=0' * once}&name={urllib.parse.quote(name, safe='')}"
    opener(urllib.request.Request(address, data=data, method="POST", headers={"Authorization": "Bearer " + token, "Content-Type": kind}), timeout=seconds).close()


def first_sign(switches: dict[str, str], now: datetime) -> None:
    """For GitHub's page job: Google makes this night's music, page and link."""
    from scripts import night_turn   # it reads this file's switch
    night_turn.Google(night_turn.store_of(switches), night_turn.day_of(now), "edition").sign()


def hand_over(switches: dict[str, str], now: datetime, start: bool, sign=lambda: None, *, opener=urllib.request.urlopen, token=cloud_identity.job_token) -> str:
    """Leaves the night's switches for the music, the page and the link, and starts the music when asked to. Returns what became of it."""
    day = str(now.astimezone(ZoneInfo("America/New_York")).date())
    key, seconds = token()[0], 10   # the edition is out and the job's time is nearly over
    put(SWITCHES_BUCKET, f"{day}.json", json.dumps(switches).encode(), "application/json", opener, key, once=False, seconds=seconds)
    if not start:
        return "the parts have their switches, nothing is started"
    # The note comes first: a start whose answer got lost is then never asked for again.
    try:
        put(SWITCHES_BUCKET, f"{day}.started", b"", "text/plain", opener, key, once=True, seconds=seconds)
    except urllib.error.HTTPError as answer:
        if answer.code != 412:
            raise
        return "the music was started before"
    try:
        sign()   # so that GitHub doesn't take the night while the music's container starts
    except Exception as fault:
        print(f"[cloud_night] no sign for GitHub's page job: {type(fault).__name__}", flush=True)
    opener(urllib.request.Request(f"https://run.googleapis.com/v2/{MUSIC_JOB}:run", data=b"{}", method="POST",
                                  headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"}), timeout=seconds).close()
    return "the music is started"


def keys_from_secrets() -> dict[str, str]:
    token = cloud_identity.job_token()[0]
    return {name: cloud_identity.secret(PROJECT, kept, token) for name, kept in KEYS.items()}


def names_for(env: dict[str, str], switches: dict[str, str]) -> dict[str, str]:
    names = {"github.repository": env["GITHUB_REPOSITORY"], "github.event.schedule": "", "github.run_id": env["GITHUB_RUN_ID"], "github.run_attempt": "1"}
    names |= {f"vars.{name}": value for name, value in switches.items()}
    return names | {f"secrets.{name}": env.get(name, "") for name in KEYS} | {f"secrets.{name}": "" for name in WITHOUT}


def machine(env: dict[str, str], now: datetime, commit: str) -> dict[str, str]:
    """What every step sees: the machine, and the names by which GitHub's run is known. The run's number is its start, so it is new each time."""
    kept = {name: env[name] for name in MACHINE if name in env}
    return kept | {"GITHUB_REPOSITORY": env["TARGET_REPOSITORY"], "GITHUB_RUN_ID": now.strftime("%Y%m%d%H%M%S"), "GITHUB_RUN_ATTEMPT": "1",
                   "GITHUB_REF_NAME": env.get("TARGET_BRANCH") or "main", "GITHUB_SHA": commit, "GITHUB_EVENT_NAME": "schedule",
                   "GITHUB_WORKFLOW": "Daily Zeitgeist Commissioning", "GITHUB_WORKFLOW_REF": f"{env['TARGET_REPOSITORY']}/{WORKFLOW}@refs/heads/main"}


def rehearsal_over(switches: dict[str, str], execution: str) -> None:
    from scripts import night_turn, prepare_cloud_rehearsal
    prepare_cloud_rehearsal.give_back(night_turn.store_of(switches | {"FIRESTORE_COLLECTION_PREFIX": ""}), execution)


def main(argv: list[str], env=None, *, run=run_step, now=None, clock=time.monotonic, keep=keep, keys=keys_from_secrets, hand_over=hand_over, over=rehearsal_over) -> int:
    env = dict(os.environ if env is None else env)
    if len(argv) != 1 or argv[0] not in JOBS:
        print("[cloud_night] refused: check, night or rehearse")
        return 2
    try:
        switches = json.loads(env["SWITCHES"])
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
        now = now or datetime.now(timezone.utc)
        base = machine(env, now, commit)
        if argv[0] != "check" and switches.get("ZEITGEIST_WRITER_ENABLED") != "true":
            print("[cloud_night] off: ZEITGEIST_WRITER_ENABLED is not true")
            return 0
        if argv[0] == "rehearse":
            base[STORED_POSTS] = "1"
        names = names_for(base | keys(), switches)
        steps = job_steps((ROOT / WORKFLOW).read_text("utf-8"), JOBS[argv[0]])
        plan = []
        for step in steps:
            if step.get("if") not in CONDITIONS:
                raise Unknown("a condition")
            outcomes = {f"steps.{each['id']}.outcome": "" for each in steps if "id" in each}
            for value in step["env"].values():
                value_of(value, names | outcomes)
            if "run" in step and not step["run"].startswith("pip install "):   # the packages are installed before this program starts
                plan.append(step)
        if not plan:
            raise Unknown("a job without steps")
        paths = kept_paths(steps) if argv[0] != "check" else []
    except (Unknown, KeyError, TypeError, ValueError, OSError, http.client.HTTPException, subprocess.CalledProcessError) as fault:
        print(f"[cloud_night] refused before the first step: {fault if isinstance(fault, Unknown) else type(fault).__name__}")
        return 2
    print(f"[cloud_night] run {base['GITHUB_RUN_ID']} of {base.get('CLOUD_RUN_EXECUTION', 'no execution')}", flush=True)   # the holds carry the first name, the claim the second
    state, ends = {"ok": True, "outputs": {}}, clock() + SECONDS
    with tempfile.TemporaryDirectory() as folder:
        for number, step in enumerate(plan):
            name = step.get("name", step.get("run", "")).strip()[:80]
            wanted, outcome = CONDITIONS[step.get("if")](state), "skipped"
            if wanted:
                told = Path(folder) / str(number)
                given = {key: value_of(value, names) for key, value in step["env"].items()}
                seconds = max(ends - clock(), LAST_STEPS if step.get("if") else 1)
                print(f"[cloud_night] {name}", flush=True)
                outcome = run(step["run"], base | given | {"GITHUB_OUTPUT": str(told)}, seconds)
                state["outputs"][step.get("id")] = outputs_in(told)
                state["ok"] = state["ok"] and outcome == "success"
            names[f"steps.{step.get('id')}.outcome"] = outcome
            print(f"[cloud_night] {name}: {outcome}", flush=True)
    if paths:
        try:
            print(f"[cloud_night] kept for a repair: {keep(paths, base['GITHUB_RUN_ID'] + '.tar.gz', env['RECOVERY_BUCKET'])} files", flush=True)
        except Exception as fault:   # the night is out or not, whatever happens to its receipt
            print(f"[cloud_night] the recovery files were not kept: {type(fault).__name__}", flush=True)
    if argv[0] == "rehearse":
        try:
            over(switches, base.get("CLOUD_RUN_EXECUTION", ""))
        except Exception as fault:   # the next one then waits until this one's time is over
            print(f"[cloud_night] the end of the rehearsal was not written: {type(fault).__name__}", flush=True)
    if argv[0] == "rehearse" and state["outputs"].get("digest", {}).get("publish_required") != "true":
        print("[cloud_night] the rehearsal made no edition", flush=True)
        return 1
    if argv[0] == "rehearse":
        print("[cloud_night] rehearsed on stored posts. NOT covered: a live read of Instagram from the cloud", flush=True)
    if argv[0] == "night":
        try:
            print(f"[cloud_night] {hand_over(switches, now, START_PARTS and state['ok'], lambda: first_sign(switches, now))}", flush=True)
        except Exception as fault:   # the edition is out or not, whatever becomes of the parts
            print(f"[cloud_night] the parts were not handed their night: {type(fault).__name__} {getattr(fault, 'code', '')}".rstrip(), flush=True)
    return 0 if state["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
