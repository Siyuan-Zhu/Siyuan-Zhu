"""No workflow turns on the night's music or the listening pages unless it also runs the step that answers the take-downs."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts import choose_music as cm
from src.zeitgeist import listen_handover

WORKFLOWS = sorted(Path(__file__).resolve().parents[1].glob(".github/workflows/*.y*ml"))
SWITCHES = (cm.SWITCH, listen_handover.ENV)
# The step that answers the take-downs counts only where it is sure to run and to be seen: in the job of the choice and before it, with
# nothing that can skip it or hide its exit code. What this reading does not know does not count. The exact lines are in GOOD.
CLOCK = f'echo "{cm.JOB_STARTED}=' + chr(36) + '(date +%s)" >> "' + chr(36) + 'GITHUB_ENV"'
JOB_IF = "\"!cancelled() && needs.synthesize-pulse.result != 'skipped'\""
GOOD = f"""name: The edition
concurrency:
  group: readme-state-writer
  cancel-in-progress: false
  queue: max
jobs:
  synthesize-pulse:
    runs-on: ubuntu-latest
    steps:
      - run: python3 scripts/refresh_daily_digest.py
        env:
          {listen_handover.ENV}: "1"
  listening:
    needs: synthesize-pulse
    if: {JOB_IF}
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - run: {CLOCK}
      - uses: actions/checkout@v4
        with:
          ref: main
      - run: pip install -r requirements.txt
      # the take-downs, whatever is switched on
      - name: Answer the take-downs of music
        env:
          STATE_STORE_BACKEND: firestore
        run: python3 scripts/make_music_right.py
      - name: Choose the night's music
        if: vars.{cm.SWITCH} == '1'
        env:
          {cm.SWITCH}: "1"
          {listen_handover.ENV}: "1"
        run: python3 scripts/choose_music.py
"""


def passes_as_off(text, switch):
    """Whether every line that names the switch, besides comments, is a plain entry with 0 or nothing. No line at all is off."""
    off = re.compile(switch + r""":\s*(0|"0"|'0'|""|'')?\s*(#.*)?""")
    return all(off.fullmatch(line) for line in map(str.strip, text.splitlines()) if switch in line and not line.startswith("#"))


def entries(lines, indent):
    """The keys at this depth with all the text under each; None when a line there is no plain key."""
    found, key = {}, None
    for line in lines:
        if line.startswith(" " * (indent + 1)):
            if key is None:
                return None
            found[key] += "\n" + line
        elif (made := re.fullmatch(r"([A-Za-z-]+):(?: +(.*))?", line[indent:])) and made[1] not in found:
            key = made[1]
            found[key] = made[2] or ""
        else:
            return None
    return found


def answered(job):
    """Whether the job answers the take-downs before it chooses any music."""
    facts = entries(job, 4)
    if facts is None or set(facts) - {"name", "needs", "if", "runs-on", "timeout-minutes", "permissions", "env", "steps"} or facts.get("if") != JOB_IF:
        return False
    steps = [entries(("        " + step).splitlines(), 8) for step in re.split(r"(?:\A|\n) {6}- +", facts.get("steps", ""))[1:]]
    if not steps or None in steps or {key: steps[0][key] for key in steps[0] if key != "name"} != {"run": CLOCK}:
        return False
    if facts.get("timeout-minutes") != str(int(cm.JOB_SECONDS // 60)):  # the choice reckons with the job's own limit
        return False
    if "GEMINI" in facts.get("env", ""):  # the step that answers needs no model, so it gets no key of one
        return False
    plain = [step if "GEMINI" not in step.get("env", "") and set(step) <= {"name", "env", "with", "uses", "run"} else {} for step in steps]
    out = [n for n, step in enumerate(plain) if step.get("uses", "").startswith("actions/checkout@") and step.get("with") == "\n          ref: main"]
    right = [n for n, step in enumerate(plain) if re.fullmatch(r"python3? scripts/make_music_right\.py", step.get("run", ""))]
    choice = [n for n, step in enumerate(steps) if "choose_music" in str(step)]
    return bool(out and right) and out[0] < right[0] < min(choice, default=len(steps))


def allowed(text, switch):
    if passes_as_off(text, switch):
        return True
    top, _, rest = "\n".join(line.rstrip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")).partition("\njobs:\n")
    jobs = [job.splitlines()[1:] for job in re.split(r"(?:\A|\n)(?=  [A-Za-z0-9_-]+:(?:\n|\Z))", rest) if job]
    one_queue = "\nconcurrency:\n  group: readme-state-writer\n  cancel-in-progress: false\n" in top + "\n"
    return (one_queue and not re.search(r"(?m)^defaults:", top) and any(map(answered, jobs))
            and all(answered(job) for job in jobs if "choose_music" in "\n".join(job)))


@pytest.mark.parametrize("switch", SWITCHES)
@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_no_workflow_turns_a_switch_on_without_the_step_that_answers_the_take_downs(path, switch):
    assert allowed(path.read_text(encoding="utf-8"), switch)


def test_the_edition_s_workflow_is_among_those_that_are_read():
    assert "daily_zeitgeist.yml" in [path.name for path in WORKFLOWS] and len(WORKFLOWS) > 5


@pytest.mark.parametrize("switch", SWITCHES)
@pytest.mark.parametrize("line, off", [
    ("", True), ("{}: 0", True), ('{}: "0"', True), ("{}: ''", True), ("{}:", True), ("# {}: 1", True), ('{}: "0"  # off', True),
    ("{}: 1", False), ('{}: "1"', False), ("{}: true", False), ("{}: " + chr(36) + "{{{{ vars.MUSIC || '0' }}}}", False),
    ("run: {}=1 python scripts/choose_music.py", False), ("run: echo {}=1 >> file", False), ("env: {{{}: 1}}", False),
])
def test_only_0_or_nothing_counts_as_off(line, off, switch):
    assert passes_as_off("    env:\n          " + line.format(switch) + "\n", switch) is off


@pytest.mark.parametrize("switch", SWITCHES)
def test_the_lines_that_are_to_go_into_the_workflow_are_allowed(switch):
    assert not passes_as_off(GOOD, switch) and allowed(GOOD, switch)


ANSWER = "        run: python3 scripts/make_music_right.py\n"


@pytest.mark.parametrize("old,new", [
    (ANSWER, ""), (ANSWER, "        run: python3 scripts/make_music_right.py || true\n"), (ANSWER, "        run: python3 scripts/make_music_right.py --first-count\n"),
    (ANSWER, "        # run: python3 scripts/make_music_right.py\n"), (ANSWER, "        run: |\n          python3 scripts/make_music_right.py\n          true\n"),
    (ANSWER, "        if: false\n" + ANSWER), (ANSWER, "        if: vars.X == '1'\n" + ANSWER), (ANSWER, "        continue-on-error: true\n" + ANSWER),
    (ANSWER, ANSWER + "        shell: bash {0} || true\n"), (ANSWER, "        'if': false\n" + ANSWER),
    ("    timeout-minutes: 15\n", "    continue-on-error: true\n"), ("    timeout-minutes: 15\n", "    defaults: {run: {shell: 'bash {0} || true'}}\n"),
    (f"    if: {JOB_IF}\n", ""), ("    timeout-minutes: 15\n", "    timeout-minutes: 5\n"), ("    timeout-minutes: 15\n", ""),
    ("  group: readme-state-writer\n", "  group: another\n"), ("  cancel-in-progress: false\n", "  cancel-in-progress: true\n"),
    (f"    if: {JOB_IF}\n", "    if: false\n"), (f"    if: {JOB_IF}\n", f"    if: vars.{cm.SWITCH} == '1'\n"),
    ("\njobs:\n", "\ndefaults:\n  run:\n    shell: bash {0} || true\njobs:\n"),
    (ANSWER, "          GEMINI_API_KEY: x\n" + ANSWER), ("    timeout-minutes: 15\n", "    env:\n      GEMINI_API_KEY: x\n"),
    ("          ref: main\n", "          ref: abc1234\n"), ("        with:\n          ref: main\n", ""), ("      - uses: actions/checkout@v4\n        with:\n          ref: main\n", ""),
    (f"      - run: {CLOCK}\n", ""), (f"      - run: {CLOCK}\n", f"      - run: pip install x\n      - run: {CLOCK}\n"),
    ("      - name: Answer the take-downs", "      - run: python3 scripts/choose_music.py\n      - name: Answer the take-downs"),
    ("      - name: Choose the night's music\n", "  another:\n    runs-on: ubuntu-latest\n    steps:\n      - name: Choose the night's music\n"),
    ("refresh_daily_digest.py\n", "refresh_daily_digest.py && python3 scripts/choose_music.py\n"),
], ids=str)
def test_a_step_that_may_not_run_first_or_not_be_seen_does_not_count(old, new):
    assert GOOD.count(old) == 1
    assert not allowed(GOOD.replace(old, new), cm.SWITCH)
