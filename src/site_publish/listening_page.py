"""Is that night's listening page up on readmeproject.app? One GET of the page, and on a music night one Range request of its sound.

A visitor's view, not check_live: no local build is needed, so the cloud can ask it. Standard library only. The page address is built
from SITE and a checked date; the sound address must match the one form the page builder writes, and only that string is asked.
Redirects are never followed, every read is capped, and any fault of the answer is a result, never an exception.
"""
from __future__ import annotations

from dataclasses import dataclass
import datetime
import http.client
from html.parser import HTMLParser
import re
from typing import Callable, Mapping
import urllib.error
import urllib.request

SITE = "https://readmeproject.app"
JAMENDO_HOST = "prod-1.storage.jamendo.com"   # src.sound.edition.JAMENDO_HOST; a test keeps them equal (that module needs more than the stdlib)
SOUND = re.compile(rf"https://{re.escape(JAMENDO_HOST)}/\?trackid=[0-9]{{1,12}}&format=mp32(?:&from=[A-Za-z0-9%._~-]{{1,200}})?")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MAX_BYTES = 2_000_000
SOUND_BYTES = 4096
TIMEOUT = 20
TEST_PAGE = b"Checking your browser before accessing"   # the host's test of a visitor, in place of the page
FAULTS = (OSError, ValueError, http.client.HTTPException)


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str]
    body: bytes


Fetch = Callable[..., Answer]   # fetch(url, headers, limit=MAX_BYTES)


@dataclass(frozen=True)
class Page:
    state: str   # "music", "quiet", "missing" or "wrong"
    reason: str
    answered: bool = True   # False when the page request got no HTTP answer, or the host tested us or said that we ask too much: that says nothing about the page


def valid_date(text: str) -> str:
    if not isinstance(text, str) or not DATE.fullmatch(text):
        raise ValueError("a listening page date is YYYY-MM-DD")
    if datetime.date.fromisoformat(text).isoformat() != text:
        raise ValueError("a listening page date is YYYY-MM-DD")
    return text


def page_url(date: str) -> str:
    return f"{SITE}/{valid_date(date)}/"


def public_listening_page(value) -> dict | None:
    """The README link's field as the public projection keeps it: exactly {date, verified_at}, both checked; else None (no link).
    A bad field never raises, so it can't block a README writer."""
    if not isinstance(value, dict) or set(value) != {"date", "verified_at"}:
        return None
    date, verified = value["date"], value["verified_at"]
    try:
        valid_date(date)
        if not isinstance(verified, str) or len(verified) > 40:
            return None
        datetime.datetime.fromisoformat(verified)
    except ValueError:
        return None
    return {"date": date, "verified_at": verified}


def plate_link(field, edition_date: str) -> str | None:
    """The night's page the README plate opens, only when the field is for the edition shown; else None (the plate links nowhere)."""
    kept = public_listening_page(field)
    if kept is None or kept["date"] != edition_date:
        return None
    return page_url(kept["date"])


def plate_title(word: str, date: str) -> str:
    """The plate's hover text: the word and the date written out, as "Commensality · 20 December 2026"."""
    day = datetime.date.fromisoformat(valid_date(date))
    return f"{word} · {day.day} {day.strftime('%B')} {day.year}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_once(url: str, headers: Mapping[str, str], limit: int = MAX_BYTES) -> Answer:
    """One request: no redirect followed, a timeout per read, and at most limit + 1 bytes read."""
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": "listening-page-check", **headers})
    try:
        with opener.open(request, timeout=TIMEOUT) as reply:
            return Answer(reply.status, {k.lower(): v for k, v in reply.headers.items()}, reply.read(limit + 1))
    except urllib.error.HTTPError as error:
        with error:
            try:
                body = error.read(limit + 1)
            except FAULTS:   # the status is the answer
                body = b""
            return Answer(error.code, {k.lower(): v for k, v in (error.headers or {}).items()}, body)


class _Parts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.canonical, self.times, self.audio, self.ready, self.title = [], [], [], [], None
        self._title = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and "canonical" in (a.get("rel") or "").split():
            self.canonical.append(a.get("href") or "")
        elif tag == "time" and "datetime" in a:
            self.times.append(a["datetime"])
        elif tag == "audio":
            self.audio.append(a.get("src") or "")
        elif tag == "div" and "bar" in (a.get("class") or "").split():
            self.ready.append(a.get("data-state"))
        elif tag == "title" and self.title is None and self._title is None:
            self._title = ""

    def handle_endtag(self, tag):
        if tag == "title" and self._title is not None:
            self.title, self._title = self._title, None

    def handle_data(self, data):
        if self._title is not None:
            self._title += data


def _sound(answer: Answer) -> bool:
    return answer.status in (200, 206) and answer.headers.get("content-type", "").startswith("audio/") and bool(answer.body)


def _how(error: BaseException) -> str:
    """How a request got no answer, for the log: the fault's class; for a fault that wraps another (a URLError), that one's class and
    errno, or its reason when it is a few plain words. Never an address, a body or a free message."""
    said = [type(error).__name__]
    inner = getattr(error, "reason", None)
    if isinstance(inner, BaseException):
        said.append(type(inner).__name__)
        if isinstance(getattr(inner, "errno", None), int):
            said.append(f"errno {inner.errno}")
    elif isinstance(inner, str) and re.fullmatch(r"[a-z ]{1,40}", inner):
        said.append(inner)
    return " ".join(said)


def verify_page(date: str, word: str, fetch: Fetch = fetch_once) -> Page:
    """music: the page for date, with word, and sound that answers. quiet: the page for date without music. Else missing or wrong."""
    address = page_url(date)
    if not word:
        return Page("wrong", "no edition word to compare")
    try:
        answer = fetch(address, {}, limit=MAX_BYTES)
    except FAULTS as error:
        return Page("missing", f"the page did not answer ({_how(error)})", answered=False)
    if answer.status == 429 or TEST_PAGE in answer.body:
        return Page("missing", f"the page did not answer (the host tests its visitors, {answer.status})", answered=False)
    if answer.status != 200:
        return Page("missing", f"the page answers {answer.status}")
    if len(answer.body) > MAX_BYTES:
        return Page("wrong", "the page is too big to be ours")
    parts = _Parts()
    parts.feed(answer.body.decode("utf-8", "replace"))
    if parts.canonical != [address]:
        return Page("wrong", "the page's canonical address is not this date's alone")
    if parts.times != [date]:
        return Page("wrong", "the page shows another date, or more than one")
    shown = (parts.title or "").split(" · ")[0].strip()
    if shown != word:
        return Page("wrong", f"the page's word is not the edition's ({len(shown)} characters shown)")
    if not parts.audio:
        return Page("quiet", "a night without music")
    if len(parts.audio) != 1 or not SOUND.fullmatch(parts.audio[0]):
        return Page("wrong", "the page's audio is not one address in the music host's form")
    if parts.ready != ["ready"]:
        return Page("wrong", "the music bar is not ready")
    try:
        heard = fetch(parts.audio[0], {"Range": "bytes=0-1023"}, limit=SOUND_BYTES)
    except FAULTS as error:
        return Page("wrong", f"the music does not answer with sound ({_how(error)})")
    if not _sound(heard):
        return Page("wrong", f"the music does not answer with sound ({heard.status})")
    return Page("music", "the page and its music answer")
