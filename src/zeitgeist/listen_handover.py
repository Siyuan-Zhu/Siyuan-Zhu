"""The edition's half of a listening page: what only the edition run knows, kept for the later join.

This module may not import src.sound (the edition run must not load it); the page's own reader checks the result later.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from typing import Any, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import own_group, run_record
from .soundtrack import photo_address

ENV = "ZEITGEIST_LISTEN_PAGE"
KIND = "listen_half"
BUDGET_SECONDS = 20.0

# Values of the crop address that belong to the edition's own size, not to the photograph.
SIZE_VALUES = frozenset({"w", "h", "q", "fm"})


class NoHalf(ValueError):
    """The night has no edition half; reason is a short code for the log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def crop_address(raw: object) -> str:
    """The photograph's address without the edition's own size; raises NoHalf when it has another form than the known one."""
    parts = urlsplit(raw if isinstance(raw, str) else "")
    query = urlencode([(name, value) for name, value in parse_qsl(parts.query) if name not in SIZE_VALUES], safe=",")
    address = urlunsplit(parts._replace(query=query, fragment=""))
    if not photo_address(address):
        raise NoHalf("no_address")
    return address


def enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """True only when the switch is exactly "1"."""
    return (os.environ if environ is None else environ).get(ENV) == "1"


def _half(pulse: Any) -> dict:
    """What only the run knows: where the lettering stands, its colours, and the photograph's address. It holds no text;
    the join takes the word, the phrase and the credit from the public feed, and needs only the words on each line."""
    from .plate.edition_lines import Unmeasurable, measure_with_colour
    from .plate.page_colours import page_colours

    if pulse.visual_medium != "PHOTOGRAPHY":
        raise NoHalf("no_photograph")
    drawn = (getattr(pulse, "_listen_inputs", None) or {}).get("drawn") or {}
    if "plan" not in drawn:
        raise NoHalf("no_template")
    src = crop_address(pulse.attribution.get("raw_crop_url"))
    try:
        part, colour = measure_with_colour(drawn["plan"], drawn["photo"], drawn["word"], drawn["gloss"],
                                           drawn["date_iso"], drawn["credit"])
    except Unmeasurable as stop:
        raise NoHalf(stop.reason) from stop
    word, phrase = part["lines"]["word"], part["lines"]["phrase"]
    texts = [line.pop("text") for line in phrase]
    if word.pop("text") != drawn["word"] or " ".join(texts) != drawn["gloss"]:
        raise NoHalf("no_text")
    for line, text in zip(phrase, texts):
        line["words"] = len(text.split())
    return {**part, "colours": page_colours(drawn["photo"], colour), "src": src}


def half_document(pulse: Any, publication_id: str) -> dict:
    """The private record of a night: its half of the listening page, or the reason there is none. Never raises.

    Only a NoHalf gives its own reason; any other fault is "failed", so that no foreign text reaches the log.
    """
    document = {"kind": KIND, "date": pulse.date, "publication_id": publication_id,
                "written_at": datetime.now(timezone.utc).isoformat(), "half": None, "reason": None}
    try:
        document["half"] = _half(pulse)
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
        document = half_document(pulse, publication_id)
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
