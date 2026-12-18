"""The edition's half of a listening page: what only the edition run knows, kept for the later join.

This module may not import src.sound (the edition run must not load it); the page's own reader checks the result later.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
import re
import unicodedata
from typing import Any, Mapping, Optional
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from . import own_group, run_record
from .soundtrack import PHOTO_PAGE, PHOTO_PROFILE, hidden_places, known_query, photo_address

ENV = "ZEITGEIST_LISTEN_PAGE"
KIND = "listen_half"
BUDGET_SECONDS = 20.0

ALT_LIMIT = 400
# Values of the crop address that belong to the edition's own size, not to the photograph.
SIZE_VALUES = frozenset({"w", "h", "q", "fm"})
_BLANKS = {"Cc", "Zl", "Zp"}
NAME_LIMIT = 120
PHRASE_LIMIT = 200
WORD_LIMIT = 60
# The page's reader refuses what these refuse; it is not loaded here, and a test holds the two together.
_LINK_CHARACTERS = re.compile(r"[A-Za-z0-9:/?&=%@._~+,!-]+")


class NoHalf(ValueError):
    """The night has no edition half; reason is a short code for the log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def clean_text(value: object) -> str:
    """Text with control characters and line breaks as spaces, other hidden characters gone, spaces joined.

    A joiner that Persian or Hindi needs for its spelling is not a hidden character and stays."""
    if not isinstance(value, str):
        return ""
    hidden = hidden_places(value)
    kept = (" " if unicodedata.category(c) in _BLANKS else "" if at in hidden else c for at, c in enumerate(value))
    return " ".join("".join(kept).split())


def _plain(value: object, limit: int) -> bool:
    """A text of 1 to limit characters, with no outer space and no hidden character."""
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
            and not hidden_places(value))


def _link(value: object, host: str) -> bool:
    """A plain https address of 600 characters or fewer on exactly this host, with no name in its query that is not known
    (no fragment: its characters leave out #)."""
    if not _plain(value, 600):
        return False
    parts = urlsplit(value)
    return parts.scheme == "https" and parts.netloc == host and _LINK_CHARACTERS.fullmatch(value) is not None and known_query(value)


def _cut(text: str, limit: int) -> str:
    """The text cut at a word within limit (hard, when one word is longer)."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    if text[limit] != " " and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip()


def _holds(text: str, access_key: str) -> bool:
    """Whether the text holds the key as written, decoded once or decoded twice."""
    for _ in range(3):
        if access_key in text:
            return True
        text = unquote(text)
    return False


def _address(raw: object, access_key: str) -> str:
    parts = urlsplit(raw) if isinstance(raw, str) else None
    if parts is None or parts.scheme != "https" or parts.hostname != "images.unsplash.com":
        raise NoHalf("no_address")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k not in SIZE_VALUES], safe=",")
    address = urlunsplit(parts._replace(query=query, fragment=""))
    if access_key and (_holds(raw, access_key) or _holds(address, access_key)):
        raise NoHalf("no_address")
    if not _link(address, "images.unsplash.com") or not photo_address(address):
        raise NoHalf("no_address")
    return address


def photo_facts(medium: Optional[str], attribution: Mapping[str, Any], alt: object, word: str,
                access_key: str = "") -> dict:
    """The photograph's address, credit and alternative text for the page; raises NoHalf with the reason."""
    if medium != "PHOTOGRAPHY":
        raise NoHalf("no_photograph")
    src = _address(attribution.get("raw_crop_url"), access_key)
    name = clean_text(attribution.get("photographer_name"))
    profile, page = attribution.get("photographer_url"), attribution.get("unsplash_url")
    if not _plain(name, NAME_LIMIT) or not _link(profile, "unsplash.com") or not _link(page, "unsplash.com"):
        raise NoHalf("no_credit")
    if not PHOTO_PROFILE.fullmatch(profile) or not PHOTO_PAGE.fullmatch(page):
        raise NoHalf("no_credit")
    text = _cut(clean_text(alt), ALT_LIMIT) or f"The photograph for {clean_text(word)}, by {name}."
    return {"src": src, "name": name, "profile": profile, "page": page, "alt": text}


def enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """True only when the switch is exactly "1"."""
    return (os.environ if environ is None else environ).get(ENV) == "1"


def _half(pulse: Any, access_key: str) -> dict:
    from .plate.edition_lines import Unmeasurable, measure_with_colour
    from .plate.page_colours import page_colours

    if pulse.visual_medium != "PHOTOGRAPHY":
        raise NoHalf("no_photograph")
    inputs = getattr(pulse, "_listen_inputs", None) or {}
    drawn = inputs.get("drawn") or {}
    if "plan" not in drawn:
        raise NoHalf("no_template")
    if not _plain(drawn["word"], WORD_LIMIT) or not _plain(drawn["gloss"], PHRASE_LIMIT):
        raise NoHalf("no_text")
    facts = photo_facts(pulse.visual_medium, pulse.attribution, inputs.get("alt"), drawn["word"], access_key)
    try:
        part, colour = measure_with_colour(drawn["plan"], drawn["photo"], drawn["word"], drawn["gloss"],
                                           drawn["date_iso"], drawn["credit"])
    except Unmeasurable as stop:
        raise NoHalf(stop.reason) from stop
    if part["lines"]["word"]["text"] != drawn["word"] or " ".join(
            line["text"] for line in part["lines"]["phrase"]) != drawn["gloss"]:
        raise NoHalf("no_text")
    return {"schema_version": 1, "date": drawn["date_iso"], "word": drawn["word"], "phrase": drawn["gloss"],
            "alt": facts["alt"], **part, "colours": page_colours(drawn["photo"], colour),
            "photo": {name: facts[name] for name in ("src", "name", "profile", "page")}}


def half_document(pulse: Any, publication_id: str, access_key: str = "") -> dict:
    """The private record of a night: its half of the listening page, or the reason there is none. Never raises.

    Only a NoHalf gives its own reason; any other fault is "failed", so that no foreign text reaches the log.
    """
    document = {"kind": KIND, "date": pulse.date, "publication_id": publication_id,
                "written_at": datetime.now(timezone.utc).isoformat(), "half": None, "reason": None}
    try:
        document["half"] = _half(pulse, access_key)
    except Exception as stop:
        document["reason"] = stop.reason if isinstance(stop, NoHalf) else "failed"
    return document


def run_half(store: Any, pulse: Any, publication_id: str, seconds: Optional[float] = None) -> str:
    """Save the night's half within the budget, on its own thread; returns the public line. Never raises.

    Past the budget the thread is abandoned and its store is closed, so it starts no new save. A save that began
    before the limit may still end after it.
    """
    checked = own_group.ClosableStore(store)
    outcome: dict = {}

    def work() -> None:
        document = half_document(pulse, publication_id, os.environ.get("UNSPLASH_ACCESS_KEY", "").strip())
        saved = run_record.write_run_record(checked, f"listen:{document['date']}", document)
        outcome["line"] = ("listen_page=" + (document["reason"] or "ready")) if saved else "listen_page=not_saved"

    try:
        finished = own_group.run_with_budget(work, BUDGET_SECONDS if seconds is None else seconds, name="listen-half")
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:
        return "listen_page=failed"
    if not finished:
        checked.close()
        return "listen_page=timeout"
    return outcome.get("line", "listen_page=failed")
