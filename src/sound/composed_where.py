"""Where everything on a composed page stands, in every window: the words and numbers for assets/composed-where.css, and the word's place on the sheet of a drawing. It knows how the letters are set
(composed_look.py) and not what moves; from where the light falls on the word is a place too."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from src.sound.composed_look import _bearing, _deep, cut_out, short
from src.sound.drawn import Layout, Lettering
from src.sound.edition import Night
from src.sound.engrave import H, W

if TYPE_CHECKING:
    from src.site_publish.composition import Composition

LONG_TITLE = 36   # letters: in a low window a longer title gets the whole width, or it would climb into the sentence
# The windows of both kinds that show least of a sheet's width or height: a word that has room in all of them has it in every one.
WINDOWS = {"wide": ((1001, 1000), (1024, 768), (1440, 900), (2560, 1080)), "upright": ((344, 882), (360, 800), (600, 960), (699, 699))}   # a larger upright window has the word on the ground (state, tablet)
SEEN = {"wide": 0.56, "upright": 0.45}   # so much of the window's height the tallest marked part has in a small frame
HIGH = 0.35       # of the photograph's height: a word whose middle stands over it has the top of its column for itself, where the credits stand otherwise
FAR = 0.55        # of the photograph's width: a word that begins beyond it leaves its bar no room beside the credits, so they stand at the other foot
FADES_LOW = {"wide": 0.15, "upright": 0.167}   # of the picture's height over a strip: so much of it runs out into the strip (composed-where.css, --run)
FADES = 0.22      # of the photograph's width: so much of it runs out into the ground on a phone held sideways
ON_A_PHONE = 1.5  # of a phone's width: so high is what it shows of a photograph over or under a word on the ground
EDGE = 22, 44     # CSS pixels: the least room beside the word, and over and under it


def toward(page: Composition) -> str | None:
    """The side of the word on which the light stands."""
    if not page.light:
        return None
    return "right" if page.light[0] + page.light[2] > page.wide[0] + page.wide[2] else "left"


def light_from(night: Night, page: Composition) -> str | None:
    """From where the light falls on the word on a phone: from the side of the photograph's light in what a phone shows of it. Where the word is as wide as the text, a light that stands all but in the middle
    falls on it from above, or from below when the word stands over the photograph."""
    if not page.light:
        return None
    middle = (page.light[0] + page.light[2]) / 2
    if page.frame == "small" and page.phone:
        return toward(page)   # there the word stands beside its light as on a computer
    if page.phone and page.frame != "side":
        return "right" if middle > (page.phone[0] + page.phone[2]) / 2 else "left"
    across = max(1.0, ON_A_PHONE * night.photo_width / night.photo_height)   # the photograph's width in windows
    off = (1 - across) * page.focus_phone[0] + across * middle - .5
    return "right" if off > 1 / 6 else "left" if off < -1 / 6 else "below" if page.stands == "head" else "above"


def over(page: Composition) -> bool:
    """Whether the word stands over a small photograph's marked parts on a phone, because its place there ends above them. Otherwise it stands at their foot."""
    return page.frame == "small" and bool(page.keep) and page.phone is not None and page.phone[3] <= min(top for _, top, _, _ in page.keep)


def beside_the_word(page: Composition, tablet: bool) -> str | None:
    """Whether the photograph of an upright window stands over a word on the ground (foot) or under it (head). None is a word that has a place on it. On a tablet such a word would be hardly larger than its
    sentence, so it stands at the foot there (composed.js)."""
    if page.phone is None or page.frame == "side":
        return "head" if page.stands == "head" else "foot"
    return "foot" if tablet and page.frame != "small" else None


def credits_left(page: Composition) -> bool:
    """Whether the credits stand at the left foot on a wide window, because the word and its bar need the right one."""
    return page.frame == "window" and page.wide[0] > FAR


def beside(page: Composition) -> str:
    """The side on which the words stand beside the photograph on a phone held sideways: the right, unless what must be seen stands so close to the photograph's right edge that it would fade there."""
    left, right = _seen(page)
    return "left" if 1 - right < min(left, FADES) else "right"


def _seen(page: Composition) -> tuple[float, float]:
    """From where to where across the photograph the parts lie that must be seen; without any, the middle that the cut keeps."""
    return min((part[0] for part in page.keep), default=page.focus[0]), max((part[2] for part in page.keep), default=page.focus[0])


def tall(page: Composition, window: str) -> float:
    """How high a small photograph is, as a share of the window: so high that the tallest thing that must be seen is as large as a visitor saw it on the card."""
    highest = max((bottom - top for _, top, _, bottom in page.keep), default=1.0)
    return min(1.0, max(0.7, SEEN[window] / highest))


@dataclass(frozen=True)
class Seat(Layout):
    deep: float = 0   # how far a letter hangs below the line, for a word of size 1 (--deep)


def seat(night: Night, page: Composition, window: str) -> Seat:
    """Where the word stands on the sheet of a drawing. The lines make way for it there, so in every window it keeps this place and size on the sheet. A wide window that shows less of the sheet moves
    the sheet, not the word, until the word can be seen whole (composed-where.css, --X and --Y)."""
    lettering = Lettering.of(night)
    _, width, cap = lettering.places(1)
    bearing = max(0.0, _bearing(lettering))           # a letter that begins left of its place is cut out of the lines from that place on (drawn.py, _stamp)
    left, top, right, bottom = page.phone if window == "upright" and page.phone else page.wide
    room = [0.0, 0.0, float(W), float(H)]             # what every window of this kind shows of the sheet, without the room at its edge
    widest = float(W)
    for across, down in WINDOWS[window]:
        scale = max(across / W, down / H)             # CSS pixels to one unit of the sheet
        middle = page.focus if window == "wide" else page.focus_phone
        for side, seen, whole in ((0, across / scale, W), (1, down / scale, H)):
            if side == 0:
                margin = (min(64, max(EDGE[0], .032 * across)) if window == "wide" else EDGE[0]) / scale   # composed-where.css, --edge
                widest = min(widest, seen - 2 * margin)
            begin, seen = ((whole - seen) * middle[side], seen) if window == "upright" else (0, whole)
            least = EDGE[side] / scale if side or window == "upright" else .032 * W   # on a wide window the text's own edge, wherever the whole width of the sheet is seen
            room[side], room[side + 2] = max(room[side], begin + least), min(room[side + 2], begin + seen - least)
    size = min(W * (right - left) / width, H * (bottom - top) / 1.06, widest / width)
    x = max(room[0] - (size * bearing if window == "wide" else 0), min(W * left, room[2] - size * width))   # its first letter is seen to begin there
    if page.frame == "paper" and cut_out(page.colours):   # it can be read only among the lines, and there they run out into the strip
        room[3] = min(room[3], H * (1 - FADES_LOW[window]) - size * _deep(lettering))
    base = max(room[1] + size * cap, min(H * (top + bottom) / 2 + size * cap / 2, room[3]))
    return Seat("left free", "by the night's file", x=x, base=base, size=size, width=size * width, cap=size * cap, bearing=bearing, deep=_deep(lettering))


def sheet(place: Seat, page: Composition, across: float, down: float) -> tuple[float, float, float]:
    """Where the sheet of a drawing lies in a wide window, and its scale: as the file asks, and moved until the word is seen whole. composed-where.css (--X, --Y) says the same.
    down is the height of the frame that the sheet fills: in the frame paper without the strip under it."""
    scale, edge = max(across / W, down / H), min(64, max(22, .032 * across))
    x, y = (across - W * scale) * page.focus[0], (down - H * scale) * page.focus[1]
    say, size = min(34, max(20, .0195 * across)), place.size * scale
    under = min(48, max(20, .044 * down)) + 1.7 * min(19, max(15, .0094 * across)) + 3.4 * say + 34   # --under: bar and sentence stand there
    if page.frame == "paper":   # the bar has a strip of its own
        under = .6 * size if page.sentence == "bar" else 3.4 * say + .1 * size
        if cut_out(page.colours):   # it can be read only where the lines are, and they run out into the strip
            under = max(0 if page.sentence == "bar" else under, FADES_LOW["wide"] * down + size * place.deep)
    begins = place.x + place.size * place.bearing
    x = min(max(x, edge - begins * scale), across - edge - (begins + place.width) * scale)
    y = min(max(y, min(0, 22 - (place.base - place.cap) * scale)), down - under - place.base * scale)
    return max(across - W * scale, min(0, x)), max(down - H * scale, y), scale


def words(night: Night, page: Composition) -> dict[str, str]:
    """data-name and value, as composed-where.css and the scripts read them."""
    found = {"frame": page.frame, "sentence": page.sentence}
    if night.piece and len(str(night.piece["title"])) > LONG_TITLE:
        found["long"] = ""
    if page.foot == "ground":
        found["foot"] = "ground"
    if page.frame == "side":
        found["side"] = "right" if page.wide[0] + page.wide[2] > 1 else "left"   # it fades to the side of the word
        if (page.wide[1] + page.wide[3]) / 2 < HIGH:
            found["high"] = ""
    if credits_left(page):
        found["credits"] = "left"
    if page.frame == "paper" and cut_out(page.colours):
        found["lies"] = "photograph"
    if stands := beside_the_word(page, tablet=False):
        found["phone"] = stands
    elif beside_the_word(page, tablet=True):
        found["tablet"] = light_from(night, replace(page, phone=None, stands="foot")) or ""
    if over(page):
        found["over"] = ""
    if beside(page) == "left":
        found["flat"] = "left"
    return found | ({"toward": toward(page), "falls": light_from(night, page)} if page.light else {})


def numbers(night: Night, page: Composition) -> dict[str, str]:
    """--name and value, for the night's own style."""
    found = {"ar": night.photo_width / night.photo_height, "wfx": page.focus[0], "wfy": page.focus[1], "pfx": page.focus_phone[0], "pfy": page.focus_phone[1], "seen": sum(_seen(page)) / 2, "foot-at": page.wide[3]}
    for prefix, box in (("w", page.wide), ("p", page.phone or page.wide)):
        found |= {prefix + name: value for name, value in zip("xywh", (box[0], box[1], box[2] - box[0], box[3] - box[1]))}
    if page.frame == "small":
        found |= {"tall": tall(page, "wide"), "ptall": tall(page, "upright")}
    if over(page):
        found["keep-at"] = min(top for _, top, _, _ in page.keep)
    if page.picture == "drawing":
        for prefix, window in (("w", "wide"), ("p", "upright")):
            place = seat(night, page, window)
            found |= {prefix + "k": place.size / W, prefix + "kx": (place.x + place.size * place.bearing) / W, prefix + "ky": place.base / H}
    shows = {}
    if page.shows:
        left, top, right, bottom = page.shows
        shows = {name: short(value * 100) + "%" for name, value in (("cl", left), ("ct", top), ("cw", right - left), ("ch", bottom - top))}
    return {name: short(value) for name, value in found.items()} | shows
