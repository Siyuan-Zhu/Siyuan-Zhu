"""The first kept copy of the site, read from the live site itself: the bucket starts empty, and without a copy the job cannot know what is up.

Every page of a night that answers, the files that its pages and style sheets name, the credits, the privacy page and the font licences. The host
never serves .htaccess, so that file is the builder's own with the policy that the live front page sends."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Callable, Iterable

from src.site_publish.listening_page import SITE, fetch_once
from src.site_publish.nightly import Red

MOST = 20_000_000


def read(into: Path, assets: Path, nights: Iterable[str], hidden: str, fetch: Callable = fetch_once) -> tuple[list[str], list[str]]:
    """The site into the folder. Returns its nights and the asked nights that it does not have, oldest first. Red when a file that a page names,
    or a sure answer, is missing."""
    folders = "|".join(["a", r"\d{4}-\d{2}-\d{2}", *([re.escape(hidden)] if hidden else [])])
    named = re.compile(rf"/((?:{folders})/[\w.-]+\.[a-z0-9]+)".encode())

    def get(path: str):
        try:
            answer = fetch(f"{SITE}/{path.removesuffix('index.html')}", {}, MOST)
        except (OSError, ValueError):
            raise Red("the live site did not answer") from None
        if answer.status == 200 and len(answer.body) <= MOST:
            return answer
        if path.endswith("/index.html") and answer.status in (302, 404):   # a page that is not there leads to the front page
            return None
        raise Red(f"the live site does not give /{path if not hidden or hidden not in path else '***'} ({answer.status})")

    front = get("index.html")
    found = {"index.html": front.body}
    pages = [f"{night}/index.html" for night in sorted(nights)] + ([f"{hidden}/index.html"] if hidden else [])
    found |= {path: answer.body for path in pages if (answer := get(path))}
    found |= {path: get(path).body for path in ("privacy/index.html", "LICENCES.txt", *(f"fonts/{file.name}" for file in (assets / "fonts").glob("OFL-*.txt")))}
    unread = list(found)
    while unread:
        for name in {match.decode() for match in named.findall(found[unread.pop()])} - set(found):
            found[name] = get(name).body
            if name.endswith(".css"):
                unread.append(name)
    policy = front.headers.get("content-security-policy", "")
    if not policy.startswith("default-src 'self';") or '"' in policy:
        raise Red("the live front page sends no policy of ours")
    found[".htaccess"] = (assets / "htaccess").read_text("utf-8").replace("{policy}", policy).encode("utf-8")
    for path, data in found.items():
        (into / path).parent.mkdir(parents=True, exist_ok=True)
        (into / path).write_bytes(data)
    there = [night for night in sorted(nights) if f"{night}/index.html" in found]
    return there, sorted(set(nights) - set(there))
