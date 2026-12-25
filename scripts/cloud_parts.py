#!/usr/bin/env python3
"""The parts of a night after its edition, in Google Cloud: runs the steps of GitHub's own jobs as their workflow files say them.

  cloud_parts.py music     the night's piece       (site_publish.yml, music)
  cloud_parts.py director  the choice of the page  (site_publish.yml, director; until that job is there, this part does nothing)
  cloud_parts.py page      the page, built and up  (site_publish.yml, publish)
  cloud_parts.py link      the profile's link      (listening_link.yml, link)

The files stay the one description of each part. This program works out their conditions and values as GitHub does. With anything that it doesn't know it
stops before the first step (exit 2). Each part is a job of its own with its own account and keys. deploy/parts/start.py starts this program, and afterwards
the next part, whatever became of this one: a night without a piece still gets its page, and the link comes off when the page isn't there.

The repository variables of the night stand in the bucket SWITCHES_BUCKET under New York's date, as JSON. Only the edition's job may write there. So no part
tells the next one anything, and only the link's job, which writes to the profile, needs a GitHub token. Each part starts with main as it is then, as on
GitHub, because the night's pick lands there after the edition. A step sees only the names that its own env and its job's env list.
"""
from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timezone
from functools import partial
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Mapping, NamedTuple
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import cloud_night, night_rows
from scripts.cloud_night import Unknown, outputs_in, run_step
from src import cloud_identity
from src.sound.by_itself import starts


class Part(NamedTuple):
    file: str | Path
    job: str
    prepares: tuple[str, ...] = ()   # steps that only make GitHub's machine ready; the container has what they bring
    planned: bool = False            # its job may not be in the file yet; then this part does nothing


PARTS = {
    "music": Part(".github/workflows/site_publish.yml", "music"),
    "director": Part(".github/workflows/site_publish.yml", "director", ("System packages for the lettering",), planned=True),
    "page": Part(".github/workflows/site_publish.yml", "publish",
                 ("System packages for the walk and the lettering", "Python packages (requirements.txt pins the drawing through its lock)", "Host tool, pinned by its checksum")),
    "link": Part(".github/workflows/listening_link.yml", "link"),
}
# Every key that the jobs name, and the secret of the owner's project that holds it. A part's account may read its own ones alone.
KEYS = {"GEMINI_API_KEY": "engine-gemini", "BFL_API_KEY": "engine-bfl", "UNSPLASH_ACCESS_KEY": "engine-unsplash", "APIFY_TOKEN": "engine-apify",
        "JAMENDO_CLIENT_ID": "page-jamendo", "HOSTINGER_API_TOKEN": "page-hostinger", "SITE_HIDDEN_PATH": "page-hidden-path", "PRIVATE_WORDS": "page-private-words",
        "PULSE_VOTE_SALT": "page-vote-salt"}
WITHOUT = {name for name in cloud_night.WITHOUT if name not in KEYS}
ACTIONS = ("actions/checkout@", "actions/setup-python@", "actions/setup-node@", "google-github-actions/auth@", "google-github-actions/setup-gcloud@")   # done before this program starts
JOB_SETTINGS = {"if", "needs", "environment", "runs-on", "timeout-minutes", "concurrency", "permissions", "env"}
STEP_SETTINGS = frozenset({"timeout-minutes", "continue-on-error", "working-directory"})
PACKAGES = re.compile(r"""(["']?)pip install [\w=:. -]+\1""")   # deploy/parts/start.py has installed them
TOP = {"name", "run-name", "on", "permissions", "concurrency", "jobs"}
BY_DAY = "config/page_by_day.json"
CAN_ASK = {"rehearsal": False, "rollback": True, "tonight": True}   # of the actions in the form of site_publish.yml; whether it needs a night
LAST_STEPS = 60   # seconds that a step has at least, when the job's time is over and the file still wants it to run

TOKEN = re.compile(r"\s*('(?:[^']|'')*'|&&|\|\||==|!=|!|\(|\)|[A-Za-z_][\w.-]*(?:\(\))?)")
STATUS = {"always()": ("success", "failure", "cancelled"), "success()": ("success",), "failure()": ("failure",), "cancelled()": ("cancelled",)}


def tokens(text: str) -> list[str]:
    found, at, text = [], 0, text.strip()
    while at < len(text):
        if not (token := TOKEN.match(text, at)):
            raise Unknown("a condition")
        found.append(token[1])
        at = token.end()
    return found


def answer(text: str, names: Mapping[str, str], status: str | None):
    """An expression of the file, as GitHub answers it: a word, or True or False. Both sides are always looked at, so an unknown name never hides."""
    left = tokens(text)

    def one():
        if not left:
            raise Unknown("a condition")
        token = left.pop(0)
        if token == "!":
            return not one()
        if token == "(":
            inner = either()
            if not left or left.pop(0) != ")":
                raise Unknown("a condition")
            return inner
        if token[0] == "'":
            return token[1:-1].replace("''", "'")
        if token in STATUS and status is not None:
            return status in STATUS[token]
        return named(token, names)

    def compared():
        first = one()
        while left and left[0] in ("==", "!="):
            same, second = left.pop(0) == "==", one()
            if not isinstance(first, str) or not isinstance(second, str):
                raise Unknown("a comparison")
            first = (first.lower() == second.lower()) is same
        return first

    def both():
        first = compared()
        while left and left[0] == "&&":
            left.pop(0)
            second = compared()
            first = second if first else first
        return first

    def either():
        first = both()
        while left and left[0] == "||":
            left.pop(0)
            second = both()
            first = first or second
        return first

    found = either()
    if left:
        raise Unknown("a condition")
    return found


def named(name: str, names: Mapping[str, str]) -> str:
    if name in names:
        return names[name]
    if re.fullmatch(r"vars\.[A-Z][A-Z0-9_]*|inputs\.[a-z_]+", name):   # a variable that nobody set; a form that nobody filled in
        return ""
    if (step := re.fullmatch(r"steps\.([\w-]+)\.outputs\.[\w-]+", name)) and f"steps.{step[1]}.outcome" in names:
        return ""
    raise Unknown("a name")


def holds(text: str | None, names: Mapping[str, str], status: str) -> bool:
    """Whether a step or a job runs. Without a word on how the steps before it ended, it runs only when they ended well."""
    if text is None:
        return status == "success"
    found = bool(answer(text, names, status))
    return found if any(token in STATUS for token in tokens(text)) else found and status == "success"


def value_of(text: str, names: Mapping[str, str]) -> str:
    if plain := re.fullmatch(r"""(["'])([^"'{}]*)\1|([\w ./:-]+)""", text):
        return plain[2] if plain[1] else plain[3]
    if text[:1] != chr(36) or not (asked := re.fullmatch(r"\{\{ ((?:(?!\}\}).)+) \}\}", text[1:])):   # the repository allows no such sign in its programs
        raise Unknown("a value")
    found = answer(asked[1], names, None)
    return found if isinstance(found, str) else str(found).lower()


def in_file(text: str, job: str) -> bool:
    return re.search(rf"(?m)^  {re.escape(job)}:", text) is not None


def job_head(text: str, job: str) -> dict:
    """What the file says of a job ahead of its steps: its condition, its env and its minutes."""
    if set(re.findall(r"(?m)^([a-z-]+):", text)) - TOP:
        raise Unknown("a setting of the whole file")
    found = re.search(rf"(?ms)^  {re.escape(job)}:\n(.*?)^    steps:\n", text)
    if not found:
        raise Unknown("the job is not there")
    head, inner = {"env": {}}, {}
    for line in found[1].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if setting := re.fullmatch(r"    ([a-z-]+):(?: (.*))?", line):
            inner = {"key": setting[1]}
            head[setting[1]] = {} if setting[1] == "env" else "" if setting[2] == ">-" else setting[2]
        elif inner.get("key") == "env" and (pair := re.fullmatch(r"      ([A-Z][A-Z0-9_]*): (.*)", line)):
            head["env"][pair[1]] = pair[2]
        elif inner.get("key") == "if":
            head["if"] += " " + line.strip()
        elif inner.get("key") not in ("permissions", "concurrency"):
            raise Unknown("a line ahead of the steps")
    if set(head) - JOB_SETTINGS:
        raise Unknown("a setting of the job")
    return head


def steps_to_run(text: str, part: Part) -> list[dict]:
    steps = cloud_night.job_steps(text, part.job, STEP_SETTINGS)
    if set(part.prepares) - {step.get("name") for step in steps}:
        raise Unknown("a step that prepared the machine is gone")
    plan = []
    for step in steps:
        if "uses" in step:
            if not step["uses"].startswith(ACTIONS):
                raise Unknown("an action")
        elif step.get("name") not in part.prepares and not PACKAGES.fullmatch(step["run"]):
            if step["run"][0] in "\"'":
                raise Unknown("a step's line in quotes")
            if "working-directory" in step or step.get("continue-on-error", "true") != "true":
                raise Unknown("a setting of a step")
            plan.append(step)
    if not plan:
        raise Unknown("a job without steps")
    return plan


def tonights_switches(bucket: str, now: datetime, token=cloud_identity.job_token, opener=urllib.request.urlopen) -> dict[str, str]:
    name = f"{now.astimezone(ZoneInfo('America/New_York')).date()}.json"
    with opener(urllib.request.Request(f"https://storage.googleapis.com/storage/v1/b/{bucket}/o/{name}?alt=media",
                                       headers={"Authorization": "Bearer " + token()[0]}), timeout=30) as given:
        found = json.loads(given.read())
    if not isinstance(found, dict):
        raise Unknown("the form of the switches")
    return found


def keys_from_secrets(wanted: set[str]) -> dict[str, str]:
    token = cloud_identity.job_token()[0] if wanted else ""
    return {name: cloud_identity.secret(cloud_night.PROJECT, KEYS[name], token) for name in wanted}


def asked_by_day(now: datetime) -> dict[str, str]:
    """What the form of site_publish.yml would say, when BY_DAY names today: {"date": today, "action": ..., "night": the form's date}. Empty on any
    other day. From 22:00 to 09:00 the file isn't even read, because GitHub starts the night's own page for the last time at 07:50."""
    there = now.astimezone(ZoneInfo("America/New_York"))
    if not 9 <= there.hour < 22:
        return {}
    asked = json.loads((ROOT / BY_DAY).read_text("utf-8"))
    if not isinstance(asked, dict):
        raise Unknown("the form of the page by day")
    if asked.get("date") != str(there.date()):
        return {}
    action, night = asked.get("action"), asked.get("night")
    # without a night a rollback would send the one before the page that is up
    fits = re.fullmatch(r"\d{4}-\d\d-\d\d", str(night)) is not None if CAN_ASK.get(action) else night is None
    if action not in CAN_ASK or not fits or set(asked) - {"date", "action", "night"}:
        raise Unknown("what the page by day is to do")
    return {"github.event_name": "workflow_dispatch", "inputs.action": action, "inputs.date": night or ""}


def turn_of(part: str, night: Mapping[str, str], now: datetime):
    """This part's side of the rule for whose night it is. None while the parts are switched off: then somebody started this one by hand."""
    if not cloud_night.START_PARTS:
        return None
    from scripts import night_turn
    return night_turn.Google(night_turn.store_of(dict(night)), night_turn.day_of(now), part)


def row_of(turn, commit: str, env: Mapping[str, str]) -> night_rows.Row:
    """What this part tells those who can't read its log here."""
    row = night_rows.Row(turn.store, turn.day, turn.part, commit, env.get("CLOUD_RUN_EXECUTION", ""))
    row.begin()
    return row


def main(argv: list[str], env=None, *, run=run_step, now=None, clock=time.monotonic, switches=tonights_switches, keys=keys_from_secrets, turn_of=turn_of, starts=starts) -> int:
    env = dict(os.environ if env is None else env)
    if len(argv) != 1 or argv[0] not in PARTS:
        print("[cloud_parts] refused: music, director, page or link")
        return 2
    part, night, by_day, commit = PARTS[argv[0]], None, {}, ""
    try:
        text = (ROOT / part.file).read_text("utf-8")
        if part.planned and not in_file(text, part.job):
            print(f"[cloud_parts] {argv[0]}: not in the file yet")
            return 0
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
        workflow = re.search(r"(?m)^name: (.+)", text)[1]
        now = now or datetime.now(timezone.utc)
        by_day = asked_by_day(now) if argv[0] == "page" else {}
        night = switches(env["SWITCHES_BUCKET"], now)   # ahead of the file, so that a refusal can be told: they name the store
        base = cloud_night.machine(env, now, commit) | {
            "GITHUB_WORKFLOW": workflow, "GITHUB_WORKFLOW_REF": f"{env['TARGET_REPOSITORY']}/{part.file}@refs/heads/main"}
        head, plan = job_head(text, part.job), steps_to_run(text, part)
        said = [head["env"], *(step["env"] for step in plan)]
        asked = {name for values in said for value in values.values() for name in re.findall(r"secrets\.([A-Z0-9_]+)", value)} & set(KEYS)
        names = {"github.ref": "refs/heads/main", "github.repository": env["TARGET_REPOSITORY"], "github.event_name": "workflow_run",
                 "needs.turn.result": "success", "needs.turn.outputs.make": "yes", "needs.turn.outputs.taken": "", "needs.turn.outputs.music": "on" * starts(ROOT),   # what GitHub's job asks before it takes a night
                 "github.event.workflow_run.conclusion": "success", "github.event.workflow_run.head_repository.full_name": env["TARGET_REPOSITORY"]}
        if token := env.get("ENGINE_GITHUB_TOKEN"):   # the link's job alone has it
            names |= {"github.token": token, "secrets.GITHUB_TOKEN": token}
        names |= by_day
        # The night's jobs hold the upload's lock as attempt 1, and GitHub may take it from them (scripts/site_publish.py, stopped_in_google). Not from this one.
        base |= {"GITHUB_EVENT_NAME": names["github.event_name"]} | ({"GITHUB_RUN_ATTEMPT": "2"} if by_day else {})
        names |= {f"vars.{name}": value for name, value in night.items()} | {f"secrets.{name}": "" for name in WITHOUT}
        wanted = holds(head.get("if"), names, "success")
        names |= {f"secrets.{name}": value for name, value in (keys(asked) if wanted else dict.fromkeys(asked, "")).items()}
        later = names | {f"steps.{step['id']}.outcome": "" for step in plan if "id" in step}
        for step in plan:
            holds(step.get("if"), later, "success")
        for value in (value for values in said for value in values.values()):
            value_of(value, later)
        whole = clock() + 60 * int(head["timeout-minutes"])
        limits = [60 * int(step.get("timeout-minutes", head["timeout-minutes"])) for step in plan]
    except (Unknown, KeyError, TypeError, ValueError, OSError, http.client.HTTPException, subprocess.CalledProcessError) as fault:
        print(f"[cloud_parts] refused before the first step: {fault if isinstance(fault, Unknown) else type(fault).__name__}")
        with suppress(Exception):
            if night is not None and not by_day and (turn := turn_of(argv[0], night, now)):
                row_of(turn, commit, env).end(night_rows.Result.REFUSED)
        return 2
    if by_day:
        print(f"[cloud_parts] page, asked for by day: {by_day['inputs.action']} {by_day['inputs.date']}".rstrip())
    turn = None if by_day else turn_of(argv[0], night, now)   # by day there is no night to share; the upload has its lock
    if turn:
        if not turn.begin():
            print(f"[cloud_parts] {argv[0]}: not started, the night is GitHub's or the store doesn't answer")
            return 0
        row = row_of(turn, commit, env)
        turn.keep_on()
        run = partial(run, lost=turn.lost)
    status, stopped_at = "success", None
    if not wanted:
        print(f"[cloud_parts] {argv[0]}: off")
    with tempfile.TemporaryDirectory() as folder:
        for number, step in enumerate(plan if wanted else ()):
            if status == "success" and clock() >= whole:
                status = "cancelled"   # as GitHub does, whatever the step that was running then says of its faults
            if turn and turn.lost():
                break
            name, outcome = step.get("name", step["run"]).strip()[:80], "skipped"
            if holds(step.get("if"), names, status):
                told = Path(folder) / str(number)
                given = {key: value_of(value, names) for key, value in (head["env"] | step["env"]).items()}
                left = whole - clock()
                print(f"[cloud_parts] {name}", flush=True)
                outcome = run(step["run"], base | given | {"GITHUB_OUTPUT": str(told)}, max(min(limits[number], left), LAST_STEPS))
                if outcome == "cancelled" and limits[number] < left:
                    outcome = "failure"   # GitHub calls a step that used up its own time failed, and a job that did cancelled
                names |= {f"steps.{step.get('id')}.outputs.{key}": value for key, value in outputs_in(told).items()}
                if outcome != "success" and status == "success" and "continue-on-error" not in step:
                    status, stopped_at = outcome, night_rows.STEPS.get(step.get("name"), night_rows.Why.OTHER)
            names[f"steps.{step.get('id')}.outcome"] = outcome
            print(f"[cloud_parts] {name}: {outcome}", flush=True)
    if turn:
        turn.end()
        result, lost = night_rows.Result, turn.lost()   # asked once: the row may wait for the store, and no sign is given any more
        row.end(result.LOST if lost else result.OFF if not wanted else {"success": result.DONE, "cancelled": result.OUT_OF_TIME}.get(status, result.FAILED), stopped_at)
        if lost:   # nothing more is touched, not even to put a page back: GitHub does that
            print(f"[cloud_parts] {argv[0]}: stopped, no sign of life got through or the night is GitHub's", flush=True)
            return 1
    return 0 if status == "success" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
