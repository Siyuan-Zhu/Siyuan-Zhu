"""The pictures of a finished page as the fresh eyes get them (principles.toml, pictures), put together from what measure.mjs took. Each is one JPEG that the spending
guard admits, and says over or under a moment only when it was taken, how loud the piece was, or what the hand did."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont

from src.site_publish.director_pages import AROUND, GAP, jpeg

LONGEST = 1600    # pixels: the longest side of a picture that spend_guard.py admits
LABEL = 34        # pixels: the line over or under a picture
TWICE = 380, 230  # pixels of the page that are shown twice as large
GLANCE = {"wide": 1 / 3, "phone": 1 / 2}   # how large a page is beside itself when somebody takes it in at first, reckoned from how far away a screen is and how sharply one sees beside the point one looks at
HELD = {"wide": 4, "phone": 2}   # so many of them from each window
HANDS = {"play": "a press on the play sign", "picture": "a press on the picture", "credit": "a finger on a link in the credits"}
RESTS = "a finger that stays on the picture"   # on a page that answers it (touch.js), in place of the press

Box = Sequence[float]


def _open(seen: Path, name: str) -> Image.Image:
    with Image.open(seen / f"{name}.png") as shot:
        return shot.convert("RGB")


def _label(sheet: Image.Image, at: tuple[int, int], words: str) -> None:
    ImageDraw.Draw(sheet).text((at[0] + 6, at[1] + 3), words, fill="white", font=ImageFont.load_default(22))


def _sheet(shots: Sequence[tuple[Image.Image, str]], under: bool = False) -> bytes:
    """Two in a row, in reading order, each with its line."""
    rows = (len(shots) + 1) // 2
    ratio = shots[0][0].height / shots[0][0].width
    wide = min((LONGEST - GAP) // 2, int((LONGEST / rows - LABEL - GAP) / ratio))
    tall = round(wide * ratio)
    sheet = Image.new("RGB", (2 * wide + GAP, rows * (tall + LABEL) + (rows - 1) * GAP), AROUND)
    for number, (shot, words) in enumerate(shots):
        left, top = number % 2 * (wide + GAP), number // 2 * (tall + LABEL + GAP)
        sheet.paste(shot.resize((wide, tall), Image.Resampling.LANCZOS), (left, top + (0 if under else LABEL)))
        _label(sheet, (left, top + (tall if under else 0)), words)
    return jpeg(sheet)


def arrival(seen: Path, seconds: Sequence[float]) -> bytes:
    """How the page comes, on a computer: its moments, each with the second at which it was taken."""
    return _sheet([(_open(seen, f"wide-arrival-{number}"), f"{number}: after {second:.1f} seconds") for number, second in enumerate(seconds, 1)])


def piece(seen: Path, moments: Sequence[Mapping[str, Any]]) -> bytes:
    """Six moments of the piece on a computer, with their second and how loud it is there."""
    def words(number: int, moment: Mapping[str, Any]) -> str:
        second, loud = moment["second"], moment["loudness"]
        return f"{number}: {moment['what']}" + ("" if second is None else f", at {int(second) // 60}:{int(second) % 60:02d}") + ("" if loud is None else f", loudness {loud} of 100")
    return _sheet([(_open(seen, f"wide-piece-{number}"), words(number, moment)) for number, moment in enumerate(moments, 1)], under=True)


def still(seen: Path, window: str) -> bytes:
    """The whole page at rest in one window, as large as it is."""
    shot = _open(seen, f"{window}-shown")
    shot.thumbnail((LONGEST, LONGEST), Image.Resampling.LANCZOS)
    return jpeg(shot)


def twice(seen: Path, window: str) -> bytes:
    """The whole page at rest in one window, small as somebody takes it in at first, and beside it as large as it is."""
    shot = _open(seen, f"{window}-shown")
    small = shot.resize((round(shot.width * GLANCE[window]), round(shot.height * GLANCE[window])), Image.Resampling.LANCZOS)
    under = shot.width > shot.height
    at = (0, small.height + GAP) if under else (small.width + GAP, 0)
    sheet = Image.new("RGB", (at[0] + shot.width, at[1] + shot.height), AROUND)
    sheet.paste(small, (0, 0))
    sheet.paste(shot, at)
    sheet.thumbnail((LONGEST, LONGEST), Image.Resampling.LANCZOS)
    return jpeg(sheet)


def _corners(saw: Mapping[str, Any]) -> Iterator[tuple[float, float]]:
    """Where two parts meet, the most telling first: the word and its sentence, the picture's own edges as far as the window shows them, the bar, the credits."""
    box = {part: [min(line[0] for line in lines), min(line[1] for line in lines), max(line[2] for line in lines), max(line[3] for line in lines)]
           for part in ("word", "sentence", "bar", "credits") if (lines := [line for text in saw["texts"] if text["part"] == part for line in text["lines"]])}
    across, down = saw["page"]
    if "word" in box:
        under = "sentence" in box and 0 <= box["sentence"][1] - box["word"][3] < TWICE[1] / 2
        yield (box["sentence"][0], (box["word"][3] + box["sentence"][1]) / 2) if under else (box["word"][0], box["word"][3])
    left, top, right, bottom = saw["figure"]
    for at in ((left, bottom), (right, top)):   # opposite corners: every side of the picture is in one of them
        if 2 < at[0] < across - 2 or 2 < at[1] < down - 2:
            yield at
    if "bar" in box:
        yield box["bar"][0], box["bar"][1]
    if "credits" in box:
        yield box["credits"][0], box["credits"][1]
    if "word" in box:
        yield box["word"][2], box["word"][1]


def places(seen: Path, sizes: Mapping[str, Any]) -> bytes:
    """Edges and the places where two parts meet, on a computer and on a phone, twice as large."""
    shots = []
    for window, many in HELD.items():
        page = _open(seen, f"{window}-shown")
        found: list[tuple[int, int]] = []
        for x, y in _corners(sizes[window]):
            left, top = (round(max(0, min(at - size / 2, whole - size))) for at, size, whole in zip((x, y), TWICE, page.size))
            if len(found) < many and all(abs(left - one) > TWICE[0] / 2 or abs(top - other) > TWICE[1] / 2 for one, other in found):
                found.append((left, top))
        shots += [(page.crop((left, top, left + TWICE[0], top + TWICE[1])), f"on a {'computer' if window == 'wide' else 'phone'}") for left, top in found]
    return _sheet([(shot, f"{number}: {words}") for number, (shot, words) in enumerate(shots, 1)])


def hand(seen: Path, kind: str, rests: bool = False) -> bytes:
    """What comes back when a visitor does one thing on a phone: before, during and after, beside each other."""
    shots = [_open(seen, f"phone-touch-{kind}-{number}") for number in (1, 2, 3)]
    sheet = Image.new("RGB", (3 * shots[0].width + 2 * GAP, 2 * LABEL + shots[0].height), AROUND)
    _label(sheet, (0, 0), f"What the visitor does: {RESTS if rests else HANDS[kind]}")
    for number, (shot, when) in enumerate(zip(shots, ("before", "during", "after"))):
        left = number * (shot.width + GAP)
        _label(sheet, (left, LABEL), when)
        sheet.paste(shot, (left, 2 * LABEL))
    sheet.thumbnail((LONGEST, LONGEST), Image.Resampling.LANCZOS)
    return jpeg(sheet)


def shown(seen: Path) -> dict[str, bytes]:
    """Every picture that this page has, by its name. A page without a piece has no "piece", and what nobody can touch has no picture."""
    measured = json.loads((seen / "measured.json").read_text("utf-8"))
    return {"arrival": arrival(seen, measured["arrival"]), "wide": still(seen, "wide"), "phone": still(seen, "phone"),
            **{f"{window}-twice": twice(seen, window) for window in GLANCE}, "places": places(seen, measured["sizes"]),
            **({"piece": piece(seen, measured["piece"])} if measured.get("piece") else {}), **{f"touch-{kind}": hand(seen, kind, kind == "picture" and measured.get("rests", False)) for kind in measured.get("touch", ())}}
