"""The photograph: nine seen side by side, the best that carries the day first. At most two looks.

The model compares and gives no score. It sees the word, the line and the reading and nothing else of the day. It is
shown only photographs that have a camera on record and that the last 30 days did not show. One is taken only when the
model called it safe.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from PIL import Image

from src.zeitgeist.adk_pipeline import _strip_code_fence
from src.zeitgeist.visual_router import critic_config

from .words import Words

LOOKS = 2
PER_SEARCH = 3
SIDE = 384  # the largest picture the spend guard prices

Row = Dict[str, Any]


@dataclass(frozen=True, repr=False)
class Photograph:
    row: Row
    looks: int
    seen: int


def question(words: Words, count: int) -> str:
    return (
        f"Word: {words.word}\nLine: {words.line}\nReading of the day: {words.reading}\n\n"
        f"Above are {count} photographs, numbered from 0. With this word and this line beside it, in which one would a "
        "stranger feel what this day was like? Meaning comes first. Beauty decides only between photographs that "
        "already carry it.\n"
        "best: up to 3 numbers, the best first, and only photographs that carry the day. An empty list if none does.\n"
        "safe: the numbers of all photographs free of violence, nudity, watermarks, memes and written words that "
        "change the meaning.\n"
        'Return JSON: {"best": [], "safe": []}'
    )


def _small(raw: bytes) -> Optional[bytes]:
    """The thumbnail at the size the spend guard prices, or None when the library sent no whole picture."""
    try:
        with Image.open(BytesIO(raw)) as image:
            small = image.convert("RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):  # what Pillow raises on a bad file
        return None
    small.thumbnail((SIDE, SIDE), Image.Resampling.LANCZOS)
    out = BytesIO()
    small.save(out, format="JPEG", quality=85)
    return out.getvalue()


def picture_part(data: bytes) -> Any:
    from google.genai import types

    return types.Part.from_bytes(data=data, mime_type="image/jpeg")


def read_choice(reply: Any, count: int) -> List[int]:
    """The safe numbers of `best` in order. An answer that cannot be read chooses nothing."""
    try:
        data = json.loads(_strip_code_fence(reply.text))
        best, safe = data["best"], data["safe"]
    except (ValueError, TypeError, KeyError, AttributeError):
        return []
    if not all(isinstance(numbers, list) and all(type(n) is int and 0 <= n < count for n in numbers)
               for numbers in (best, safe)):
        return []
    return [n for n in dict.fromkeys(best) if n in safe]


def choose_photograph(
    words: Words, *, client: Any, model: str, search: Callable[[str, int], Sequence[Row]],
    evidence: Callable[[Row], Optional[Mapping[str, Any]]], used_photos: Sequence[str] = (),
    part: Callable[[bytes], Any] = picture_part,
) -> Optional[Photograph]:
    """The photograph, or None when no look finds one.

    `search(query, page)` gives candidate rows with `photo_id` and `thumb_bytes`, PER_SEARCH a page, pages from 1.
    Photo ids are strings, as in `used_photos`.
    `evidence(row)` gives the photograph's provenance, or None when there is none to be had.
    """
    known = set(used_photos)
    seen = looks = 0
    for page in range(1, LOOKS + 1):
        rows: List[Row] = []
        contents: List[Any] = []
        for query in words.searches:
            for row in search(query, page)[:PER_SEARCH]:
                picture = None if row["photo_id"] in known else _small(row["thumb_bytes"])
                known.add(row["photo_id"])
                found = evidence(row) if picture else None
                if found and found.get("classification") == "PHOTOGRAPHY":
                    contents += [f"Photograph {len(rows)}", part(picture)]
                    rows.append(dict(row, media_provenance=dict(found)))
        if not rows:
            continue
        seen, looks = seen + len(rows), looks + 1
        contents.append(question(words, len(rows)))
        reply = client.models.generate_content(model=model, contents=contents, config=critic_config(model))
        best = read_choice(reply, len(rows))
        if best:
            return Photograph(rows[best[0]], looks, seen)
    return None
