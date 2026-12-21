#!/usr/bin/env python3
"""Did a night publish on both surfaces? One line naming each, green or red.

  check_published.py DATE [--wait SECONDS] [--expect-link yes|no]

It reads README.md on GitHub (the contents API at the main branch, which the raw CDN would serve minutes late) and readmeproject.app/DATE/.
Green: the README shows DATE's edition and links exactly to that night's page, which answers with its music; or it is a night without
music and the README has no link. Red otherwise, with the surface that is missing or does not match. Exit 0 green, 1 red; any fault is
a red line, never a traceback. --wait polls the README for the link (a writer was just asked to add it). --expect-link no: a missing
link is named, not red.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import html
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.site_publish.listening_page import FAULTS, _NoRedirect, fetch_once, page_url, valid_date, verify_page

EDITION = re.compile(r"daily_pulse_light\.webp\?v=([0-9]{4}-[0-9]{2}-[0-9]{2})-([0-9a-f]{6,64})")
WORD = re.compile(r'<img [^>]*daily_pulse_light\.webp[^>]*\balt="([^"]*)"')
COMMENT = re.compile(r"<!--.*?-->", re.S)
# Each address on the site, beginning where a link can begin; inside another address (?r=..., notreadmeproject.app) it is not seen.
MENTION = re.compile(r"(?<![^\s\"'(<\[>])(?:https?:)?(?://)?(?:www\.)?readmeproject\.app[^\s\"'<>)\]]*", re.I)
SLUG = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
POLL = 30
_open = urllib.request.build_opener(_NoRedirect).open


@dataclass(frozen=True)
class Readme:
    date: str | None
    revision: str | None
    word: str | None
    links: tuple[str, ...]


def readme_facts(text: str) -> Readme:
    text = COMMENT.sub("", text)
    edition, alt = EDITION.search(text), WORD.search(text)
    word = html.unescape(alt.group(1)).split(" — ")[0].strip() if alt else None
    return Readme(edition.group(1) if edition else None, edition.group(2) if edition else None, word,
                  tuple(html.unescape(found) for found in MENTION.findall(text)))


def read_readme_from_github() -> str:
    slug = os.environ.get("TARGET_REPO_SLUG") or "Siyuan-Zhu/Siyuan-Zhu"
    if not SLUG.fullmatch(slug) or ".." in slug:
        raise ValueError("TARGET_REPO_SLUG is not owner/name")
    headers = {"Accept": "application/vnd.github.raw", "User-Agent": "check-published"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/repos/{slug}/contents/README.md?ref=main", headers=headers)
    with _open(request, timeout=20) as reply:
        if reply.status != 200:
            raise OSError(f"the README answers {reply.status}")
        body = reply.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("the README is too big to be ours")
    return body.decode("utf-8")


def _shown(text: str) -> str:
    """Text from the README, printed on one line: control characters escaped, at most 120 characters."""
    return text.encode("unicode_escape").decode("ascii")[:120]


def judge(date: str, readme: Readme, page, expect_link: bool) -> tuple[bool, str, str]:
    """(green, what the README says, what the site says)."""
    target = page_url(date)
    said = f"edition {readme.date or 'none'} {readme.revision or ''}".rstrip()
    site = f"readmeproject.app/{date}/ {page.state}" + ("" if page.state == "music" else f" ({page.reason})")
    linked = readme.links == (target,)
    said += (f", link to readmeproject.app/{date}/" if linked else
             ", no link" if not readme.links else ", links to " + " ".join(_shown(link) for link in readme.links[:3])
             + (f" +{len(readme.links) - 3} more" if len(readme.links) > 3 else ""))
    if not readme.word:
        return False, said + " (no edition word)", site
    if readme.date != date:
        return False, said + f" (not {date}'s edition)", site
    if readme.links and not linked:
        return False, said + " (wrong address)", site
    if page.state in ("missing", "wrong"):
        return False, said + (" (dead link)" if linked else ""), site
    if page.state == "quiet":
        return (not linked), said + (" (a link on a night without music)" if linked else ", quiet night: no link by rule"), site
    if not linked:
        return (not expect_link), said + (" (switch off)" if not expect_link else " (no link to the listening page)"), site
    return True, said, site


def _seconds(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("--wait is zero or more seconds")
    return value


class _Refused(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Refused(message)


def _done(readme: Readme, date: str, page) -> bool:
    return readme.date == date and (page.state == "quiet" or readme.links == (page_url(date),))


def main(argv=None, *, fetch=fetch_once, read_readme=read_readme_from_github, sleep=time.sleep) -> int:
    parser = _Parser(description="One line: is the night on the README and on readmeproject.app?")
    parser.add_argument("date", nargs="?", default=os.environ.get("NIGHT_CHECKED") or None)   # a workflow passes it through the environment
    parser.add_argument("--wait", type=_seconds, default=0)
    parser.add_argument("--expect-link", choices=("yes", "no"), default=os.environ.get("EXPECT_LINK") or "yes")
    try:
        args = parser.parse_args(argv)
    except _Refused:
        print("[published] ? readme: not asked · site: not asked (bad arguments) · red")
        return 1
    if not args.date:
        print("[published] ? readme: not asked · site: not asked (no date) · red")
        return 1
    try:
        date = valid_date(args.date)
    except ValueError:
        print(f"[published] {_shown(args.date)} readme: not asked · site: not asked (not a date) · red")
        return 1
    expect = args.expect_link == "yes"
    try:
        readme = readme_facts(read_readme())
    except FAULTS as error:
        print(f"[published] {date} readme: unreadable ({type(error).__name__}) · site: not asked · red")
        return 1
    page = verify_page(date, readme.word or "", fetch)
    left = args.wait
    while expect and left > 0 and not _done(readme, date, page):
        step = min(POLL, left)
        sleep(step)
        left -= step
        try:
            readme = readme_facts(read_readme())
        except FAULTS as error:
            print(f"[published] {date} readme: unreadable while waiting ({type(error).__name__}) · site: not asked again · red")
            return 1
        page = verify_page(date, readme.word or "", fetch)
    green, said, site = judge(date, readme, page, expect)
    print(f"[published] {date} readme: {said} · site: {site} · {'green' if green else 'red'}")
    return 0 if green else 1


if __name__ == "__main__":
    raise SystemExit(main())
