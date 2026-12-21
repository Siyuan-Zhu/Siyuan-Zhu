#!/usr/bin/env python3
"""Check the README as GitHub renders it: the plate is one link to that night's page around one picture, and GitHub's
sanitizer kept the address, the hover text, both themes' images and the alt text.

  check_readme_render.py DATE [README] [--if-linked]

It sends the README to GitHub's Markdown API (POST /markdown, gfm, this repository) with GITHUB_TOKEN and reads the HTML back.
Exit 0 when the plate is whole, 1 with one line per fault. With --if-linked, a README that does not link to DATE's page is not
sent (a night whose page has not answered yet). Nothing is written anywhere.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.site_publish.listening_page import page_url, valid_date

PLATE = "daily_pulse_"


class _Plate(HTMLParser):
    """Each <a> with what it holds: its attributes, whether a <picture> is inside, and the images inside that picture."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._open, self._in_picture = [], None, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self._open = {"attrs": attrs, "picture": False, "sources": [], "imgs": []}
            self.links.append(self._open)
        elif self._open is not None and tag == "picture":
            self._open["picture"], self._in_picture = True, True
        elif self._open is not None and self._in_picture and tag == "source":
            self._open["sources"].append(attrs)
        elif self._open is not None and self._in_picture and tag == "img":
            self._open["imgs"].append(attrs)

    def handle_endtag(self, tag):
        if tag == "picture":
            self._in_picture = False
        elif tag == "a":
            self._open, self._in_picture = None, False


def _version(address: str) -> str:
    return address.split("?v=", 1)[1] if "?v=" in address else ""


def plate_faults(html: str, date: str) -> list[str]:
    """What GitHub's rendering lost of the linked plate for DATE; an empty list when it is whole."""
    url = page_url(valid_date(date))
    parser = _Plate()
    parser.feed(html)
    links = [link for link in parser.links if link["attrs"].get("href") == url]
    if len(links) != 1:
        return [f"no link to {url} (found {len(links)})"]
    link, faults = links[0], []
    if not link["attrs"].get("title"):
        faults.append("the link has no title (hover text)")
    if not link["picture"]:
        return faults + ["the link holds no picture"]
    dark = [s for s in link["sources"] if s.get("media") == "(prefers-color-scheme: dark)" and PLATE + "dark." in (s.get("srcset") or "")]
    light = [i for i in link["imgs"] if PLATE + "light." in (i.get("src") or "")]
    if len(dark) != 1:
        faults.append("the picture has no dark plate source")
    if len(light) != 1:
        return faults + ["the picture has no light plate image"]
    if not light[0].get("alt"):
        faults.append("the plate image has no alt text")
    if dark and _version(dark[0].get("srcset", "")) != _version(light[0].get("src", "")):
        faults.append("the two plates carry different versions")
    return faults


def render(text: str, token: str, repo: str) -> str:
    body = json.dumps({"text": text, "mode": "gfm", "context": repo}).encode("utf-8")
    request = urllib.request.Request("https://api.github.com/markdown", data=body, method="POST", headers={
        "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return answer.read().decode("utf-8")


def main(argv=None, *, fetch=render) -> int:
    argv = sys.argv[1:] if argv is None else argv
    words = [word for word in argv if not word.startswith("--")] or [os.environ.get("NIGHT_CHECKED", "")]   # a workflow passes the date through the environment
    if not words[0]:
        print("usage: check_readme_render.py DATE [README] [--if-linked]")
        return 2
    date, readme = words[0], Path(words[1]) if len(words) > 1 else REPO_ROOT / "README.md"
    try:
        valid_date(date)
    except ValueError:
        print(f"[readme-render] {date[:20]!r} is not a date: nothing checked")
        return 1
    text = readme.read_text(encoding="utf-8")
    if "--if-linked" in argv and f'href="{page_url(valid_date(date))}"' not in text:
        print(f"[readme-render] {date} the README does not link to the night's page: nothing to check")
        return 0
    try:
        html = fetch(text, os.environ.get("GITHUB_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "Siyuan-Zhu/Siyuan-Zhu"))
    except Exception as fault:   # no answer from GitHub is a red, never a pass
        print(f"[readme-render] {date} GitHub did not render the README ({type(fault).__name__})")
        return 1
    faults = plate_faults(html, date)
    for fault in faults:
        print(f"[readme-render] {date} {fault}")
    if not faults:
        print(f"[readme-render] {date} the plate links to the night's page as GitHub shows it")
    return 1 if faults else 0


if __name__ == "__main__":
    raise SystemExit(main())
