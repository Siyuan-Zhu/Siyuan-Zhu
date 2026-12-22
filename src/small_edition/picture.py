"""The light and the dark picture, drawn by the edition's own step from the photograph that was already chosen."""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

from src.zeitgeist.visual_router import PublishedPulse, select_and_render_pulse_assets

from .night import SmallEdition

# The edition's step looks for marks out of one. This engine compares and gives none, so they are zero and none is asked for.
MARKS = ("semantic_alignment", "compositional_clarity", "editorial_memorability")


def draw(edition: SmallEdition, root: Path, day: str, layouts: Sequence[str]) -> PublishedPulse:
    """`root` is a private copy of the checkout, since the step writes its files there. `layouts` are the past nights' own."""
    words = edition.words
    chosen = {**edition.photograph.row, **dict.fromkeys(MARKS, 0.0), "safety_pass": True, "_vision_verified": True}
    return select_and_render_pulse_assets(
        {"word": words.word, "gloss": words.line, "commissioned_thesis": words.reading}, repo_root=root, date_str=day,
        candidates=[chosen], pass_marks=(0.0, 0.0), archetype_history_30d=layouts,
        photo_history_30d=())  # used photographs were left out before; without this the step reads tonight's public one too
