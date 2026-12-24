"""What can stand on tonight's photograph, before anybody composes.

A director can't see that a line has no colour to be read in on a tablet on its side. So every frame, place and cut is tried here with the photograph's own colours, and the director is told what is
left. Whatever is told holds for all of it: every focus, ground and light that is named. What isn't known yet (what must be seen, the page's own colours) is asked again by legible.settle and
composition.read.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import combinations
from typing import Any, Iterator, Mapping, Sequence

import numpy as np
from PIL import Image

from src.site_publish import legible
from src.site_publish.composition import BESIDE_IT, FADED, FOOT, FRAMES, ON_IT, Box, Composition
from src.site_publish.quiet import Place
from src.sound.cast import _LUMINANCE, _linear
from src.sound.composed_look import _least_lit, _mix
from src.sound.composed_where import SEEN, toward
from src.sound.edition import TEXT_CONTRAST
from src.sound.scene import LARGE_CONTRAST

SENTENCES = {"bar": "over the bar", "word": "under the word"}
GROUNDS = "dark", "light"   # the darkest and the palest of the photograph
CUTS = {True: 11, False: 21}   # so many are tried, from one edge of the photograph to the other: of a small one, and of one that fills the window's width
TRIES = 4             # so many colours of one light are looked up in the photograph
LIGHTS_UP = 80   # percent of its color that a word may have before its light comes. With more it is nearly as bright from the start, and nobody sees it light up
HEIGHTS = .7, .85, 1.   # of a small photograph: how high it gets depends on what must be seen, and nobody has said that yet


@dataclass(frozen=True)
class Stand:
    """What holds together for a place on a computer, in one frame, with the sentence at one place."""

    phone: tuple[str, ...]                          # what goes with it on a phone: letters, foot, head
    focus: tuple[tuple[int, int], ...] = ()         # the cuts it holds for, in thousandths; none is every cut
    ground: str | None = None                       # the ground it holds for; None is either
    still: bool = True                              # whether it holds when no light moves
    lights: tuple[int, ...] = ()                    # the lit places whose light may move
    barred: tuple[int, ...] = ()                    # and those whose light may not

    def told(self, frame: str) -> str:
        lights, focus = " or ".join(map(str, self.lights)), " or ".join(f"{least} to {most}" if least < most else str(least) for least, most in self.focus)
        light = "" if self.still and not self.barred else f"only when light {lights} moves" if not self.still else f"no light but {lights} moves" if lights else "no light moves"
        return (f"on a {self.ground} ground: " if self.ground else "") + "; ".join(filter(None, [", ".join(self.phone), f"frame.focus {focus} from the {'left' if frame == 'small' else 'top'}" if focus else "", light]))


Stands = Mapping[str, Mapping[str, Mapping[str, Mapping[str, Sequence[Stand]]]]]   # by picture, frame, place on a computer, and where the sentence stands: one for either ground, or one for each


def told(stands: Stands, resting: str | None = None) -> dict[str, Any]:
    """In words for whoever composes, without the arrangement on a phone that rests."""
    return {picture: {frame: {place: {where: " / ".join(replace(one, phone=tuple(name for name in one.phone if name != resting)).told(frame) for one in found) for where, found in ways.items()} for place, ways in places.items()} for frame, places in frames.items()}
            for picture, frames in stands.items()}


def ideas(stands: Stands) -> set[tuple[str, str, str]]:
    """Every picture, frame and mover that can be put together on this photograph."""
    movers = lambda picture, one: ("color",) if picture == "drawing" else (*(("strokes", "nothing") if one.still else ()), *(("light",) if one.lights else ()))
    return {(picture, frame, moves) for picture, frames in stands.items() for frame, places in frames.items() for ways in places.values() for found in ways.values() for one in found for moves in movers(picture, one)}


def not_told(stands: Stands, page: Mapping[str, Any], resting: str | None = None) -> str:
    """What a refused page took that isn't in the list, in words for whoever composed it. The list may leave out what would have held, so it only explains a refusal and never makes one."""
    try:
        picture, frame, word, where = page["picture"]["kind"], page["frame"]["kind"], page["word"], SENTENCES[page["sentence"]]
        found = stands[picture].get(frame, {}).get(word["wide"], {}).get(where)
        if not found:
            return f"the list has no place {word['wide']} for a {picture} in the frame {frame} with the sentence {where}"
        phones = dict.fromkeys(name for one in found for name in one.phone if name != resting)
        return "" if word["phone"] in phones else f"with {word['wide']} in the frame {frame} and the sentence {where} the list has on a phone only {', '.join(phones)}, and you took {word['phone']}"
    except (KeyError, TypeError):
        return ""


class _Tones:
    """The photograph's colours by their light alone, each on the darkest and on the palest ground."""

    def __init__(self, photograph: Image.Image) -> None:
        self.seen = _linear(np.asarray(photograph.convert("RGB").resize(legible.LOOKED_AT, Image.Resampling.BOX), float)) @ _LUMINANCE
        every = np.array(sorted(_in_it(legible.Palette(photograph))))
        self.all, self.grounds = every[:, None], every[[0, -1]]
        self.apart = (np.maximum(self.all, self.grounds) + .05) / (np.minimum(self.all, self.grounds) + .05)
        self.dim = np.array([[_light(_mix(_gray(tone), _gray(ground), _least_lit(_gray(tone), _gray(ground)) / 100)) for ground in self.grounds] for tone in every])   # as a word is before its light has come

    def read(self, lines: Sequence[legible.Line]) -> dict[str, np.ndarray]:
        """For each of the page's colours the tones that read on all of its lines, on either ground. dim is the word that waits for its light."""
        found = {"ink": self.apart >= TEXT_CONTRAST, "accent": self.apart >= LARGE_CONTRAST, "word": np.ones_like(self.apart, bool), "dim": np.ones_like(self.apart, bool)}
        for line, low, high in legible._behind(lines, self.seen):
            stands = self.apart >= line.least if line.fades else True
            found[line.colour] &= legible._reads(self.all, line, low, high) & stands
            if line.colour == "word":
                found["dim"] &= legible._reads(self.dim, line, low, high)
        found["dim"] &= found["word"]
        return found


def lights_up(photograph: Image.Image) -> dict[str, bool]:
    """Whether somebody would see a word light up that stands on this ground at the foot or the head of a phone. There it can be read before its light comes, as small letters are, so where even the
    photograph's strongest color is no more than readable the word is nearly as bright from the start."""
    tones = _Tones(photograph)
    return {name: any(_least_lit(_gray(float(tone)), _gray(float(ground)), TEXT_CONTRAST) <= LIGHTS_UP for tone, apart in zip(tones.all[:, 0], tones.apart[:, number]) if apart >= TEXT_CONTRAST)
            for number, (name, ground) in enumerate(zip(GROUNDS, tones.grounds))}


def _in_it(palette: legible.Palette) -> Iterator[float]:
    """The light of every colour that settle may take, each once: one that is only the mean of its neighbours isn't in the photograph."""
    tones: dict[float, list[np.ndarray]] = {}
    for light, colour in zip(np.round(_linear(palette.few) @ _LUMINANCE, 3), palette.few):
        tones.setdefault(float(light), []).append(colour)
    for light, colours in tones.items():
        if any(palette.has(legible._hex(colour)) for colour in colours[::max(1, len(colours) // TRIES)]):
            yield light


def _gray(light: float) -> str:
    share = 12.92 * light if light <= .0031308 else 1.055 * light ** (1 / 2.4) - .055
    return "#" + f"{round(255 * min(1, max(0, share))):02x}" * 3


def _light(colour: str) -> float:
    return float(_linear(np.array([int(colour[1:3], 16)] * 3, float)) @ _LUMINANCE)


def _holds(*found: Mapping[str, np.ndarray]) -> np.ndarray:
    """Whether one ink, one accent and one word read on all of these windows: for a page on which no light moves and for one on which it does, on either ground."""
    ink, accent, word, dim = (np.logical_and.reduce([one[name] for one in found]).any(axis=0) for name in ("ink", "accent", "word", "dim"))
    return np.array([ink & accent & word, ink & accent & dim])


def can_stand(photograph: Image.Image, wide: Mapping[str, Place], phone: Mapping[str, Place], lit: Sequence[Box], drawn: str | None, width: float, cap: float, letters: int) -> Stands:
    """What can stand on this photograph at all. drawn is the ground that its drawing needs, "dark" or "pale", or None when there is none. width and cap are the word's at size 1, letters are the
    sentence's."""
    shape, tones = photograph.width / photograph.height, _Tones(photograph)
    lines = lambda page, upright: [line for line in legible.written(page, shape, width, cap, letters) if (legible.WINDOWS[line.window][0] <= legible.WINDOWS[line.window][1]) == upright]
    said: dict[str, dict[str, dict[str, dict[str, Sequence[Stand]]]]] = {}
    for picture, frame, sentence in ((picture, frame, sentence) for picture in ("photograph", *(("drawing",) if drawn else ())) for frame in FRAMES for sentence in SENTENCES):
        if picture == "drawing" and frame in FADED:
            continue
        fits = lambda place: picture == "photograph" or (place.ink == "light") == (drawn == "dark")   # the word of a drawing is read against its lines, which are light on a dark ground only where the photograph is light
        there = {}
        for name, box in ((name, place.box) for name, place in phone.items() if frame not in FADED and fits(place)):   # beside a photograph that fades every line stands on the ground there
            page = _page(picture, frame, sentence, box, box)
            every = legible.written(page, shape, width, cap, letters)
            if (frame == "paper" or box[3] <= FOOT) and legible._leads(every, page, shape, width) and legible.on_a_line(every, page, shape):
                there[name] = tones.read(lines(page, True))
        for place, box in ((name, place.box) for name, place in wide.items() if fits(place)):
            if frame != "paper" and box[3] > FOOT or not legible.comes_first(_page(picture, frame, sentence, box, None), shape, width, cap, letters):
                continue
            if picture == "drawing":   # the lines make way for the word, and what stands on them is measured on the finished page
                found: Sequence[Stand] = [Stand((*there, *BESIDE_IT))]
            else:
                found = _stand(_page(picture, frame, sentence, box, None), there, lit, lambda page: tones.read(lines(page, False)), lambda page: not legible.crowded(page, shape, width, cap, letters))
            if found:
                said.setdefault(picture, {}).setdefault(frame, {}).setdefault(place, {})[SENTENCES[sentence]] = found
    return said


def _stand(page: Composition, there: Mapping[str, Mapping[str, np.ndarray]], lit: Sequence[Box], read: Any, has_room: Any) -> list[Stand]:
    small = page.frame == "small"
    cuts = [round(at / (CUTS[small] - 1), 3) for at in range(CUTS[small])]
    side = lambda light: toward(replace(page, light=light)) if small else "right"
    sides = {name: tuple(number for number, light in enumerate(lit, 1) if side(light) == name) for name in ("right", "left")}
    pages = {name: [[*_heights(replace(page, focus=(cut, .5) if small else (.5, cut), light=light))] for cut in cuts]
             for name, light in (("right", None), ("left", (0., 0., .001, .001))) if name == "right" or sides[name]}
    found = {name: [[read(one) for one in cut] for cut in each] for name, each in pages.items()}
    room = {name: np.array([[all(map(has_room, cut))] for cut in each]) for name, each in pages.items()}   # for the bar, on either ground
    ways = {"still": room["right"] & np.array([np.logical_and.reduce([_holds(one)[0] for one in cut]) for cut in found["right"]])}   # with no light the word stands as if it came from the right
    ways |= {name: room[name] & np.array([np.logical_and.reduce([_holds(one)[1] for one in cut]) for cut in found[name]]) for name in found if sides[name]}
    stands = [one for ground in range(len(GROUNDS)) if (one := _most(ways, ground))]
    said = []
    for ground, chosen, holds in stands:
        fits = [name for name, on_a_phone in there.items() if all(_holds(found["right"][at][0], on_a_phone)[int(way != "still"), ground] for at in np.flatnonzero(holds) for way in chosen)]
        lights = tuple(sorted(number for way in chosen for number in sides.get(way, ())))
        said.append(Stand((*fits, *BESIDE_IT), () if holds.all() else tuple(_runs(cuts, holds)), GROUNDS[ground], "still" in chosen, lights, tuple(number for number in range(1, len(lit) + 1) if number not in lights)))
    return [replace(said[0], ground=None)] if len(said) == 2 and replace(said[0], ground=None) == replace(said[1], ground=None) else said


def _most(ways: Mapping[str, np.ndarray], ground: int) -> tuple[int, tuple[str, ...], np.ndarray] | None:
    """The most that holds together on this ground: which of the ways a light can move, and for which cuts. All that is told has to be true at once."""
    tried = [(ground, chosen, np.logical_and.reduce([ways[way][:, ground] for way in chosen])) for count in range(len(ways), 0, -1) for chosen in combinations(ways, count)]
    best = max(tried, key=lambda one: int(one[2].sum()) * len(one[1]))
    return best if any(_runs(range(len(best[2])), best[2])) else None


def _heights(page: Composition) -> Iterator[Composition]:
    """A small photograph in each height that it can get."""
    yield from (replace(page, keep=((0., 0., .001, min(1., SEEN["wide"] / high)),)) for high in HEIGHTS) if page.frame == "small" else (page,)


def _runs(cuts: Sequence[float], holds: np.ndarray) -> Iterator[tuple[int, int]]:
    """Each unbroken run of cuts that hold. A single cut between others that don't is left out: a hair beside it the page would be refused."""
    start = None
    for at, good in enumerate([*holds, False]):
        if good and start is None:
            start = at
        elif not good and start is not None:
            if start in (0, len(cuts) - 1) or at - 1 > start:
                yield round(1000 * cuts[start]), round(1000 * cuts[at - 1])
            start = None


def _page(picture: str, frame: str, sentence: str, wide: Box, phone: Box | None) -> Composition:
    """A page of which nothing is settled but where its lines stand. Without a place on a phone the word stands at the photograph's foot there."""
    focus = ((phone[0] + phone[2]) / 2 if phone else .5, .5)
    return Composition(picture=picture, frame=frame, place="", moves="nothing", bar="line", arrival="photograph", sentence=sentence, verb="", by="", says="", on="", wide=wide, phone=phone,
                       focus=focus, focus_phone=focus, shows=None, keep=(), light=None, starts=None, colours={}, of={}, icon=(0, 0, 1, 1), finish="color", foot="ground" if frame == "window" else "photograph",
                       stands=ON_IT if phone else "foot")
