"""One page from the night's file (src/site_publish/composition.py): build() asks nobody, and the same file gives the same page.

The file says what tonight is: which picture, how it stands in the window, where the word lies on it, what moves with the piece, which bar, what comes first,
and where each colour comes from. This module turns it into the page's words (the data- attributes of <html>) and numbers (night.css). How each part looks
in every window is in assets/composed.css, and how it moves in assets/composed.js and bar.js. The photograph itself is never changed: the page may cut it at
the window's edge, let its edge run out, and let a light that is lit in it grow with the piece.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import gzip
from html import escape
import io
import re
from typing import TYPE_CHECKING, Mapping

from src.sound import engrave
from src.sound.drawn import Lettering, Layout, _font, set_round_the_word
from src.sound.edition import TEXT_CONTRAST, FONTS, Night, contrast
from src.sound.engrave import H, W
from src.sound.listen_page import ART, SITE, TAB_ICON, TAB_LOADS, Picture, _credits_html, _date_text, _figure, _icon_links, _sound_html
from src.sound.scene import LARGE_CONTRAST

if TYPE_CHECKING:
    from src.site_publish.composition import Box, Composition

SOFT = 1 / 16     # a light fades out over half its own size, and at least over this share of the photograph
LONG_TITLE = 36   # letters: in a low window a longer title gets the whole width, or it would climb into the sentence
# The windows of both kinds that show least of a sheet's width or height: a word that has room in all of them has it in every one.
WINDOWS = {"wide": ((1001, 1000), (1024, 768), (1440, 900), (2560, 1080)), "upright": ((344, 882), (360, 800), (600, 960), (699, 699))}   # a larger upright window has the word on the ground (state, tablet)
LINE = 0.78       # so much of the quiet colour a line of one pixel has (composed.css)
SEEN = {"wide": 0.56, "upright": 0.45}   # so much of the window's height the tallest marked part has in a small frame
HIGH = 0.35       # of the photograph's height: a word whose middle stands over it has the top of its column for itself, where the credits stand otherwise
FAR = 0.55        # of the photograph's width: a word that begins beyond it leaves its bar no room beside the credits, so they stand at the other foot
FADES_LOW = {"wide": 0.15, "upright": 0.167}   # of the picture's height over a strip: so much of it runs out into the strip (composed.css, --run)
FADES = 0.22      # of the photograph's width: so much of it runs out into the ground on a phone held sideways
ON_A_PHONE = 1.5  # of a phone's width: so high is what it shows of a photograph over or under a word on the ground
LEFT = 0.3        # at least so much of the photograph's width and height shows in a small frame
EDGE = 22, 44     # CSS pixels: the least room beside the word, and over and under it


def unbuilt(page: Composition) -> str | None:
    """Why this page can't be built yet, in a sentence for whoever composed it. The file knows more parts than there are pages for."""
    if page.place == "page":
        return "no page is built yet whose word stands beside the photograph: it lies on a quiet part of it"
    if page.picture == "drawing" and page.arrival != "lines":
        return "in a drawing the lines come first, because its word is cut out of them"
    if page.shows and min(page.shows[2] - page.shows[0], page.shows[3] - page.shows[1]) < LEFT:
        return f"too little of the photograph shows: at least {LEFT:.0%} of its width and height stay"
    return None


@dataclass(frozen=True)
class ComposedPage:
    """A night, its composition and, for a drawing, its files by name (drawing_files)."""

    night: Night
    composition: Composition
    drawing: Mapping[str, bytes] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if why := unbuilt(self.composition):
            raise ValueError(why)

    @property
    def css(self) -> str:
        return night_css(self.night, self.composition)

    def html(self, files: Mapping[str, str], marks: Mapping[str, str], privacy_link: bool | None = None) -> str:
        return html(self.night, self.composition, files, marks, privacy_link)


def _short(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _mix(one: str, other: str, part: float) -> str:
    """The colour that has this part of the first, the rest of the second."""
    mine, theirs = ([int(colour[at:at + 2], 16) for at in (1, 3, 5)] for colour in (one, other))
    return "#" + "".join(f"{round(a * part + b * (1 - part)):02x}" for a, b in zip(mine, theirs))


def _quiet(ink: str, ground: str) -> str:
    """The colour of a bar at rest: well behind the ink, and never so faint that its line is lost."""
    return next((quiet for part in range(62, 100, 2) if contrast(_mix(quiet := _mix(ink, ground, part / 100), ground, LINE), ground) >= LARGE_CONTRAST), ink)


def _least_lit(word: str, ground: str, least: float = LARGE_CONTRAST) -> int:
    """How much of its colour a letter keeps that no light has reached yet, in percent: 56, and more where that can't be read. The browser's mix (oklab) is
    a little darker than _mix, hence the tenth."""
    return next((part for part in range(56, 100, 2) if contrast(_mix(word, ground, part / 100), ground) >= least * 1.1), 100)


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


def state(night: Night, page: Composition) -> dict[str, str]:
    """The words of the page, as the style and the scripts read them."""
    words = {"layout": "composed", "picture": "photograph", "frame": page.frame, "sentence": page.sentence, "moves": page.moves,
             "bar": page.bar, "arrival": page.arrival, "state": "ready"}
    if not night.piece:
        del words["bar"]   # nothing counts, and nothing waits for it
    if touch := touched(page):
        words["touch"] = touch
    if page.picture == "drawing":
        words["asked"] = "drawing"   # composed.js puts it in the photograph's place; without a script the photograph stays
    if night.piece and len(str(night.piece["title"])) > LONG_TITLE:
        words["long"] = ""
    if page.foot == "ground":
        words["foot"] = "ground"
    if page.frame == "side":
        words["side"] = "right" if page.wide[0] + page.wide[2] > 1 else "left"   # it fades to the side of the word
        if (page.wide[1] + page.wide[3]) / 2 < HIGH:
            words["high"] = ""
    if credits_left(page):
        words["credits"] = "left"
    if page.frame == "paper" and cut_out(page.colours):
        words["lies"] = "photograph"
    if stands := beside_the_word(page, tablet=False):
        words["phone"] = stands
    elif beside_the_word(page, tablet=True):
        words["tablet"] = light_from(night, replace(page, phone=None, stands="foot")) or ""
    if over(page):
        words["over"] = ""
    if beside(page) == "left":
        words["flat"] = "left"
    return words | ({"toward": toward(page), "falls": light_from(night, page)} if page.light else {})


def touched(page: Composition) -> str | None:
    """What a hand finds beyond the plain press."""
    return None if page.touch == "press" else page.touch


def _bearing(lettering: Lettering) -> float:
    """How far right of its place the word's first letter begins to be seen, in ems; the sentence under it begins there too."""
    font, first = _font(lettering.font, lettering.weight, 1000), lettering.word[0]
    inked = font.getmask(first).getbbox()   # getbbox of the font says 0 for every letter that begins right of its place
    return (font.getbbox(first, anchor="ls")[0] + (inked[0] if inked else 0)) / 1000


def _deep(lettering: Lettering) -> float:
    return _font(lettering.font, lettering.weight, 1000).getbbox(lettering.word, anchor="ls")[3] / 1000


def tall(page: Composition, window: str) -> float:
    """How high a small photograph is, as a share of the window: so high that the tallest thing that must be seen is as large as a visitor saw it on the card."""
    highest = max((bottom - top for _, top, _, bottom in page.keep), default=1.0)
    return min(1.0, max(0.7, SEEN[window] / highest))


def night_css(night: Night, page: Composition) -> str:
    """The numbers and colours of the night."""
    lettering, line = Lettering.of(night), night.word_line
    _, width, cap = lettering.places(1)
    font = _font(lettering.font, lettering.weight, 1000)
    ascent, descent = font.getmetrics()
    family, italic, _ = FONTS[line.font]
    colours = page.colours
    values = {
        "ar": _short(night.photo_width / night.photo_height), "wfx": _short(page.focus[0]), "wfy": _short(page.focus[1]), "pfx": _short(page.focus_phone[0]), "pfy": _short(page.focus_phone[1]),
        "wf": family, "wt": line.weight, "ws": "italic" if italic else "normal", "tr": _short(line.tracking) + "em",
        "wl": _short(width), "cap": _short(cap), "bear": _short(_bearing(lettering)), "mid": _short((ascent - descent) / 2000), "deep": _short(_deep(lettering)),
        "bg": colours["ground"], "ink": colours["ink"], "accent": colours["accent"], "word": colours["word"], "beside": colours["word"] if contrast(colours["word"], colours["ground"]) >= LARGE_CONTRAST else colours["ink"],
        "least-lit": f"{_least_lit(colours['word'], colours['ground'])}%", "seen": _short(sum(_seen(page)) / 2), "quiet": _quiet(colours["ink"], colours["ground"]),
        "foot-lit": f"{_least_lit(colours['word'], colours['ground'], TEXT_CONTRAST)}%"}
    for prefix, box in (("w", page.wide), ("p", page.phone or page.wide)):
        values |= {prefix + name: _short(value) for name, value in zip("xywh", (box[0], box[1], box[2] - box[0], box[3] - box[1]))}
    if page.frame == "small":
        values |= {"tall": _short(tall(page, "wide")), "ptall": _short(tall(page, "upright"))}
    if over(page):
        values["keep-at"] = _short(min(top for _, top, _, _ in page.keep))
    if page.shows:
        left, top, right, bottom = page.shows
        values |= {name: _short(value * 100) + "%" for name, value in (("cl", left), ("ct", top), ("cw", right - left), ("ch", bottom - top))}
    if page.picture == "drawing":
        for prefix, window in (("w", "wide"), ("p", "upright")):
            place = seat(night, page, window)
            values |= {prefix + "k": _short(place.size / W), prefix + "kx": _short((place.x + place.size * place.bearing) / W), prefix + "ky": _short(place.base / H)}
    values["foot-at"] = _short(page.wide[3])
    if page.light:
        left, top, right, bottom = page.light
        wide, high = max((right - left) / 2, SOFT), max((bottom - top) / 2, SOFT)
        values |= {name: _short(value) for name, value in (("gx", left - wide), ("gy", top - high), ("gw", right - left + 2 * wide), ("gh", bottom - top + 2 * high),
                                                          ("mx", (left + right) / 2), ("my", (top + bottom) / 2))}
    return ":root{" + "".join(f"--{name}:{value};" for name, value in values.items()) + "}\n"


@dataclass(frozen=True)
class Seat(Layout):
    deep: float = 0   # how far a letter hangs below the line, for a word of size 1 (--deep)


def seat(night: Night, page: Composition, window: str) -> Seat:
    """Where the word stands on the sheet of a drawing. The lines make way for it there, so in every window it keeps this place and size on the sheet. A wide window that shows less of the sheet moves
    the sheet, not the word, until the word can be seen whole (composed.css, --X and --Y)."""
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
                margin = (min(64, max(EDGE[0], .032 * across)) if window == "wide" else EDGE[0]) / scale   # composed.css, --edge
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
    """Where the sheet of a drawing lies in a wide window, and its scale: as the file asks, and moved until the word is seen whole. composed.css (--X, --Y) says the same.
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


def cut_out(colours: Mapping[str, str]) -> bool:
    """Whether a drawing's word is cut out of its lines: it has a colour that can't be read on the ground, so the lines grow strong round it, and round every other word they grow thin."""
    return contrast(colours["word"], colours["ground"]) < LARGE_CONTRAST


def drawing_files(night: Night, page: Composition, drawing: engrave.Drawing) -> dict[str, bytes]:
    """The files of a drawing (engrave.draw_photograph): its lines twice, each making way for the word in one kind of window, and once whole, and its colours. A visitor loads one."""
    out, lettering = io.BytesIO(), Lettering.of(night)
    drawing.ink.save(out, "WEBP", quality=88)
    lines = {f"{window}.bin": gzip.compress(engrave.seal(set_round_the_word(drawing.raw, lettering, seat(night, page, window), calm=not cut_out(page.colours)), out.getvalue(), str(night.date)), 9, mtime=0)
             for window in WINDOWS if window == "wide" or page.phone}
    lines["flat.bin"] = gzip.compress(engrave.seal(drawing.raw, out.getvalue(), str(night.date)), 9, mtime=0)   # on a phone held sideways the word stands beside the drawing, and on an upright one it may stand over or under it
    return {**lines, "ink.webp": out.getvalue()}


def _photograph(night: Night, page: Composition, marks: Mapping[str, str]) -> str:
    """The photograph's own element, as the scenes of the other pages write it."""
    image = re.search(r"<img .*?>", _figure(night, False, Picture(), "room", True, marks))[0]
    shape = night.photo_width / night.photo_height
    high = f"{round((82 if page.frame == 'paper' else 100) * shape)}vh"   # its width follows the height that its frame gives it
    small = f"(max-aspect-ratio:1/1) {round(100 * tall(page, 'upright') * shape)}vh,{round(100 * tall(page, 'wide') * shape)}vh"
    image = re.sub(r'sizes="[^"]*"', f'sizes="{small if page.frame == "small" else f"max(100vw,{high})"}"', image)
    return image.replace('fetchpriority="high"', 'loading="lazy"') if page.picture == "drawing" else image   # there the press asks for it


def _sentence(night: Night, page: Composition) -> str:
    """The night's sentence, and in its place what the word itself says, when a hand asks for it."""
    return f'<span>{escape(night.phrase)}</span> <span class="sense">{escape(page.sense)}</span>' if page.sense else escape(night.phrase)


def _head(night: Night, files: Mapping[str, str], marks: Mapping[str, str]) -> str:
    fonts = dict.fromkeys((FONTS[night.phrase_lines[0].font][2], FONTS[night.word_line.font][2]))
    return "\n".join([
        f"<title>{escape(night.word)} · {_date_text(night.date)}</title>",
        f'<meta name="description" content="{escape(f"{night.word}. {night.phrase}")}">',
        f'<link rel="canonical" href="{SITE}/{night.date}/">',
        _icon_links(f"/{night.date}/", marks, files),
        *(f'<link rel="preload" href="{files[name]}" as="font" type="font/woff2" crossorigin>' for name in fonts)])


def html(night: Night, page: Composition, files: Mapping[str, str], marks: Mapping[str, str], privacy_link: bool | None = None) -> str:
    """The page. files names the shared files, marks the night's own; the bar, the credits and the links are those of every night page (listen_page.py)."""
    folder = f"/{night.date}/"
    words = "".join(f' data-{name}="{escape(value)}"' if value else f" data-{name}" for name, value in state(night, page).items())
    scheme = "dark" if int(page.colours["ground"][3:5], 16) < 128 else "light"
    drawing = ""
    if page.picture == "drawing":
        named = {name: folder + marks[f"{name if name == 'wide' or page.phone else 'flat'}.bin"] for name in (*WINDOWS, "flat")} | {"ink": folder + marks["ink.webp"], "night": str(night.date)} | ({"from": str(list(page.starts))} if page.starts else {})
        drawing = "".join(f' data-{name}="{escape(value)}"' for name, value in named.items())
    upper, italic = " data-upper" if night.word_line.upper else "", " data-italic" if night.phrase_lines[0].italic else ""
    touch = touched(page)
    light = ('<i class="light" aria-hidden="true"></i>' if page.light else "") + ('<i class="dawn" aria-hidden="true"></i>' if touch == "linger" else "")
    hand = f'<link rel="stylesheet" href="{files["touch.css"]}">\n<script src="{files["touch.js"]}" defer></script>\n' if touch else ""
    engraving = f'<script src="{files["engraving.js"]}" defer></script>\n' if drawing else ""
    art = [f"{folder}{escape(marks[name])} {size}w" for size, name in ART.items() if name in marks]
    sound = _sound_html(night, 2, art, photograph=len(art) == 1) if night.piece else ""
    bar = f'<script src="{files["bar.js"]}" defer></script>\n' if night.piece else ""
    return f"""<!doctype html>
<html lang="en"{words}>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<meta name="referrer" content="no-referrer">
<meta name="color-scheme" content="{scheme}">
<meta name="theme-color" content="{page.colours["ground"]}" data-play="{page.colours["ground"]}">
{_head(night, files, marks)}
<link rel="stylesheet" href="{files["composed.css"]}">
{hand}<link rel="stylesheet" href="{folder}{marks["night.css"]}">
<script src="{files["composed.js"]}"{drawing}></script>
<main><figure>{_photograph(night, page, marks)}{light}</figure><h1 class="word"{upper}><span>{escape(night.word)}</span></h1><p class="phrase"{italic}>{_sentence(night, page)}</p>{sound}</main>
{_credits_html(night, privacy_link, icon=marks.get(TAB_ICON.format(TAB_LOADS)), shown="Drawn from a photograph by" if drawing else "Photograph:")}
<i id="end" hidden></i>
{engraving}{bar}</html>
"""
