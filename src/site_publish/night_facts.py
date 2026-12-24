"""A real night as the art director gets it: its words, its photograph, and what code finds on it (quiet.py, lit.py, legible.py). Nothing is chosen here."""
from __future__ import annotations

import io
from itertools import zip_longest
import sys
from typing import Any, Callable, Mapping, Sequence

from PIL import Image

from src.site_publish import legible, lines, lit, quiet, standing
from src.site_publish.composer import Tonight
from src.site_publish.composition import Impossible, Reason
from src.site_publish.foretold import Foretold
from src.sound import engrave
from src.sound.drawn import Lettering
from src.sound.edition import Night

PHONE = 390 / 844                       # an upright window, wide by high
LOOKS = (0.5, 0.25, 0.75, 0.0, 1.0)     # where it can stand on a photograph as high as it is: the director says so later (frame.focus)
SHOWN, QUALITY = 1200, 85               # pixels: the longest side of the photograph with the places drawn in


def _lettered(night: Night) -> tuple[float, float]:
    _, width, cap = Lettering.of(night).places(1)
    return width, cap


def _on_a_phone(photograph: Image.Image, shape: float, lights: Sequence[quiet.Box]) -> list[quiet.Place]:
    """The quiet places of every stretch that an upright window can show, the best of each stretch first, so that no side of the photograph is left out."""
    share = min(1.0, PHONE * photograph.height / photograph.width)
    stretches = [((1 - share) * look, (1 - share) * look + share) for look in LOOKS]
    each = [quiet.places(photograph, shape, (left, 0, right, 1), lit=lights) for left, right in stretches]
    found: list[quiet.Place] = []
    for place in (place for rank in zip_longest(*each) for place in rank if place):
        if all(quiet._apart(place.box, other.box) for other in found):
            found.append(place)
    return found[:len(quiet.LETTERS)]


def tonight(night: Night, photograph: bytes, mime: str) -> Tonight:
    with Image.open(io.BytesIO(photograph)) as opened:
        image = opened.convert("RGB")
    width, cap = _lettered(night)
    lights = lit.lights(photograph)
    wide, phone = quiet.places(image, cap / width, lit=lights), _on_a_phone(image, cap / width, lights)
    shown = image.copy()
    shown.thumbnail((SHOWN, SHOWN))
    drawn = []
    for places in (wide, phone):
        data = io.BytesIO()
        quiet.marked(shown, places, lights).save(data, "JPEG", quality=QUALITY)
        drawn.append(data.getvalue())
    piece: Mapping[str, Any] | None = {name: night.piece[name] for name in ("title", "maker")} if night.piece else None
    drawing = lines.seen(photograph)
    lettered = [dict(zip(quiet.LETTERS, places)) for places in (wide, phone)]
    return Tonight(night.word, night.phrase, photograph, tuple(drawn), mime, wide, phone, lights, quiet.goes_on(image), piece, drawing, standing.lights_up(image),
                   standing.can_stand(image, *lettered, lights, drawing and drawing[0], width, cap, len(night.phrase)))


def fit(night: Night, photograph: bytes, drawings: dict[str, engrave.Drawing] | None = None) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """What puts the colours of a page right, so that every line on this photograph can be read, and says what else would stop the finished page."""
    with Image.open(io.BytesIO(photograph)) as opened:
        image = opened.convert("RGB")
    width, cap = _lettered(night)
    foretold = Foretold(night, photograph, drawings)

    def settled(file: dict[str, Any]) -> dict[str, Any]:
        reasons: list[Reason] = []
        try:
            file = legible.settle(file, image, width, cap, len(night.phrase))
        except Impossible as fault:
            reasons += fault.reasons
            file = legible._on_the_ground(file, foretold.palette)   # its colors as the page would have them, or a reason is told that isn't one
        try:
            file = foretold.settle(file)
        except Impossible as fault:
            reasons += fault.reasons
        except Exception as fault:   # it only spares a build: what it can't work out is left to the finished page
            print(f"nothing foretold: {type(fault).__name__}", file=sys.stderr)
        if reasons:   # all of them at once, or each costs the director an answer of its own
            raise Impossible(*reasons, file=file)
        return file

    return settled
