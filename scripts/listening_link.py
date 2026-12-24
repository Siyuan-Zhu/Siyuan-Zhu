#!/usr/bin/env python3
"""Add (or remove) the README's link to that night's listening page, in canonical state only. The README is rebuilt after it.

  listening_link.py --switch on|off [--date DATE]

With the switch on, it writes listening_page = {date, verified_at} on the current pulse when the page for the edition's date is up,
with or without music (src/site_publish/listening_page.py); the README plate then opens that page. With the switch off, it removes a link
that is there. It never writes for a date that is not the edition's, and the store writes only if the pulse is still that edition.
No page by 11:25 ET on the day is red (output red=true; the workflow fails after rebuilding the README); before that it waits. One line out; in a workflow it also sets the outputs
changed (true when the field changed: rebuild the README), check (true when check_published should run) and date.
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.site_publish.listening_page import fetch_once, page_url, valid_date, verify_page

EASTERN = ZoneInfo("America/New_York")
DEADLINE = datetime.time(11, 25)


NIGHT_LINK = re.compile(r"readmeproject\.app/[0-9]{4}-[0-9]{2}-[0-9]{2}/")
TRIES, PAUSE = 3, 10   # a page that does not answer is asked again before its link comes off


def _outputs(changed: bool, check: bool, date: str, red: bool = False, unseen: bool = False) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(f"changed={'true' if changed else 'false'}\ncheck={'true' if check else 'false'}\ndate={date}\n")
            if red:
                out.write("red=true\n")
            if unseen:   # the link stands without GitHub seeing the page: the workflow does not read it from here
                out.write("unseen=true\n")


def _night_links(text: str) -> tuple[str, ...]:
    from scripts.check_published import readme_facts   # the repo root is on sys.path (above)
    return tuple(link for link in readme_facts(text).links if NIGHT_LINK.search(link))


def _proof(value: str | None) -> tuple[str | None, str]:
    """The Mac job's proof (the sha256 of the page its green check proved on the host), and a note when it is not taken. GitHub
    cannot check the sha against anything, so the owner's dispatch is what is trusted; the sha records what the Mac checked."""
    if not value:
        return None, ""
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        return None, " · proof ignored: not a sha256"
    actor, owner = os.environ.get("GITHUB_TRIGGERING_ACTOR"), os.environ.get("GITHUB_REPOSITORY_OWNER")
    if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or not actor or actor != owner:
        return None, " · proof ignored: not dispatched by the owner"
    return value, ""


def _verify(date, word, fetch, pause):
    page = verify_page(date, word, fetch)
    for _ in range(TRIES - 1):
        if page.state in ("music", "quiet"):
            break
        pause(PAUSE)
        page = verify_page(date, word, fetch)
    return page


def main(argv=None, *, store=None, fetch=fetch_once, now: datetime.datetime | None = None, readme: str | None = None,
         pause=time.sleep) -> int:
    parser = argparse.ArgumentParser(description="Add or remove the README link to that night's listening page.")
    # a workflow passes both through the environment (SWITCH, NIGHT), so no shell variable is written in the workflow
    parser.add_argument("--switch", choices=("on", "off"), default="on" if os.environ.get("SWITCH") == "on" else "off")
    parser.add_argument("--date", default=os.environ.get("NIGHT") or None)
    parser.add_argument("--proof", default=os.environ.get("PROOF") or None)   # the Mac job's dispatch passes it (input proof)
    args = parser.parse_args(argv)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if store is None:
        from src.state_store import get_state_store
        store = get_state_store(repo_root=REPO_ROOT)
    pulse = store.load_pulse_state()
    edition = str(pulse.get("date") or pulse.get("date_iso") or "")[:10]
    word, publication = str(pulse.get("word") or ""), pulse.get("publication_id")
    current = pulse.get("listening_page")
    text = readme if readme is not None else (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    on_readme = _night_links(text)   # the published README, from this run's checkout of main
    if args.switch == "off":   # needs no date: whatever link there is comes off
        removed = bool(current) and store.set_listening_page(None, publication_id=publication)
        changed = removed or bool(on_readme)
        named = [NIGHT_LINK.search(link).group(0).split("/")[1] for link in on_readme]   # the night the README links, when no edition is named
        label = args.date or edition or (named[0] if named else "-")
        print(f"[listening-link] {label} switch off: " + ("link removed" if changed else "no link, nothing to do"))
        _outputs(changed, changed, label if changed else "")
        return 0
    try:
        date = valid_date(args.date) if args.date else valid_date(edition)
    except ValueError:
        print("[listening-link] not a date: nothing written")
        _outputs(False, False, "")
        return 1
    if date != edition:
        print(f"[listening-link] {date} the edition is {edition or 'none'}, not {date}: no link")
        _outputs(False, False, date)
        return 0
    page = _verify(date, word, fetch, pause)   # every run: a link stays only while its page answers
    linked_here = isinstance(current, dict) and current.get("date") == date
    if page.state in ("music", "quiet"):   # the plate opens the night's page every night it answers, with or without music
        wrote = False
        if not linked_here:
            record = {"date": date, "verified_at": now.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")}
            wrote = store.set_listening_page(record, publication_id=publication)
            if not wrote:
                print(f"[listening-link] {date} the edition moved on: no link")
                _outputs(False, False, date)
                return 0
        changed = wrote or on_readme != (page_url(date),)
        print(f"[listening-link] {date} " + ("linked: the page answers" if wrote else
                                             "linked in state, not on the README: rebuild" if changed else "already linked"))
        _outputs(changed, True, date)
        return 0
    if not page.answered:   # no HTTP answer at all from here: it says nothing about the page (21 Dec, GitHub's runners)
        how = page.reason.removeprefix("the page did not answer ")
        proof, note = _proof(args.proof)
        if linked_here:
            changed = on_readme != (page_url(date),)
            print(f"[listening-link] {date} kept: GitHub got no answer {how}" + (" · rebuild" if changed else ""))
            _outputs(changed, False, date, unseen=True)
            return 0
        if proof:
            record = {"date": date, "verified_at": now.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")}
            if not store.set_listening_page(record, publication_id=publication):
                print(f"[listening-link] {date} the edition moved on: no link")
                _outputs(False, False, date)
                return 0
            print(f"[listening-link] {date} linked on the Mac's check {proof[:12]}: GitHub got no answer {how}")
            _outputs(True, False, date, unseen=True)
            return 0
    else:
        note = ""
    dropped = bool(current) and store.set_listening_page(None, publication_id=publication)
    changed = dropped or bool(on_readme)
    gone = " · link removed" if changed else ""
    deadline = datetime.datetime.combine(datetime.date.fromisoformat(date), DEADLINE, EASTERN)
    if now.astimezone(EASTERN).date() > deadline.date():
        print(f"[listening-link] {date} an earlier night without a page ({page.reason}): no link; it was red on its day{gone}")
        _outputs(changed, changed, date)
        return 0
    if now >= deadline:   # red, but the README is rebuilt first (the workflow fails on red after its last step)
        print(f"[listening-link] {date} no listening page by 11:25 ET ({page.reason}): no link{gone} · red")
        _outputs(changed, False, date, red=True)
        return 0
    print(f"[listening-link] {date} waiting: {page.reason}{gone}{note}")
    _outputs(changed, False, date)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
