"""One night of the art director from its record to the page it chose: the real photograph, the real builder and measurements, and whoever answers as ask.
Nothing here pays, uploads or writes outside work."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from src.site_publish import night_facts
from src.site_publish.art_director import ArtDirector, Asking, Night, night
from src.site_publish.composed_build import Builder
from src.site_publish.composer import Built
from src.site_publish.questions import kept_pages


def director(record: Mapping[str, Any], plates: Path, photograph: bytes, mime: str, ask: Asking, work: Path, until: float, lately: Sequence[Sequence[str]] = (), plain: Built | None = None, **more: Any) -> ArtDirector:
    """The art director of the night that this record holds. work keeps the finished pages, so that a night which is begun again builds none twice."""
    builder = Builder(record, plates, photograph, work / "built", until)
    return ArtDirector(str(builder.night.date), night_facts.tonight(builder.night, photograph, mime), lately, kept_pages(builder, work / "pages"), ask, plain,
                       fit=night_facts.fit(builder.night, photograph, builder.drawings), **more)


def whole(*given: Any, **more: Any) -> Night:
    return night(director(*given, **more))
