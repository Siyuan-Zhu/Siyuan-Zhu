"""The page of one night from its file, as build_site takes it. The page job calls this, and so does whoever looks at the page before it goes up."""
from __future__ import annotations

import io

from PIL import Image

from src.site_publish import lines
from src.site_publish.composition import Composition, Impossible
from src.sound import engrave, shade
from src.sound.composed import ComposedPage, drawing_files, unbuilt
from src.sound.edition import Night
from src.sound.tab_icon import Icon, icons


def page_of(night: Night, page: Composition, photograph: bytes) -> ComposedPage:
    """The page, with its drawing where it has one. Raises Impossible with a sentence for whoever composed it."""
    if why := unbuilt(page):
        raise Impossible(why)
    if page.moves == "shade":
        try:
            return ComposedPage(night, page, {shade.NAME: shade.cover(photograph, page.colours["ground"])})
        except shade.NoShade as why:
            raise Impossible(str(why)) from None
    if page.picture != "drawing":
        return ComposedPage(night, page)
    with Image.open(io.BytesIO(photograph)) as opened:
        size = opened.size
    if not lines.drawable(*size):
        raise Impossible("this photograph can't be drawn: it isn't three wide by two high")
    ink = page.colours["ink"]
    try:
        drawing = engrave.draw_photograph(photograph, own=ink)
    except engrave.NoDrawing:
        raise Impossible("this photograph can't be drawn: its light and dark make no lines") from None
    if why := lines.upside_down(drawing, page.colours["ground"], ink):
        raise Impossible(why)
    return ComposedPage(night, page, drawing_files(night, page, drawing))


def icon_of(page: Composition, photograph: bytes) -> dict[int, bytes]:
    """The night's icon by size, from the thing that the file names; nothing when no subject reads as small as a tab."""
    return icons(photograph, Icon(page.finish, page.icon), None, (page.colours["ground"], page.colours["accent"]))
