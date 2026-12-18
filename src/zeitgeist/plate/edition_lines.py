"""Where the edition put its lines of type: the part of a listening record that comes from the plate.

measure() reads the plan that drew (never a fresh plan) and gives the template, the photograph's box,
the lines and, for lettering set on the photograph, the three inks, in the shape the page reads.
"""

from __future__ import annotations

from . import edition_look as L

# The fonts the listening page has a file for. The edition run may not import src.sound, so the names are kept here.
PAGE_FONTS = frozenset({"corm", "corm_i", "instr", "instr_i", "caslond", "marc", "gloock"})
MAX_PHRASE_LINES = 4


class Unmeasurable(ValueError):
    """The plate cannot be described to the page; reason is a short code for the log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def _line(text: str, st: L.Style, align: str, x: float, base: float) -> dict:
    if st.key not in PAGE_FONTS:
        raise Unmeasurable("unknown_font")
    asc, desc = st.ascent_descent()
    return {"text": text, "align": align, "x": round(x, 2), "base": round(base, 2), "size": round(st.size, 2),
            "tracking": round(st.tracking / st.size, 4), "upper": bool(st.upper), "font": st.key, "weight": st.weight,
            "lh": round(st.line_height, 2), "asc": round(asc, 2), "desc": round(desc, 2), "cap": round(L._cap(st), 2)}


def measure(plan: L.NightPlan, photo, word: str, gloss: str, date_iso: str, credit: str) -> dict:
    """The edition part of a record for the plan that drew: raises Unmeasurable when the page cannot show it."""
    return measure_with_colour(plan, photo, word, gloss, date_iso, credit)[0]


def measure_with_colour(plan: L.NightPlan, photo, word: str, gloss: str, date_iso: str, credit: str):
    """measure, and the photograph's colour when the plate coloured the word with it (else None)."""
    if plan.template not in L.TEMPLATES:
        raise Unmeasurable("no_template")
    facts = L.analyse_photo(photo)
    coloured = plan.colour_on and facts.colour is not None
    with L.use_lettering(plan.lettering):
        if plan.template in L.ON_PHOTO:
            placed = plan.placement or L.place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, word, gloss,
                                                        date_iso, credit, facts)
            if placed is None:
                raise ValueError("no calm placement for an on-photo template")
            drawn = list(placed["lines"])
            ink, word_fill, stop_fill = L._photo_inks(plan, placed, facts)
            inks = {"word": _hex(word_fill), "phrase": _hex(ink), "stop": _hex(stop_fill)}
            height, width, tall = 800.0, L.WIDTH, 800
            coloured = coloured and L.word_takes_colour(placed["lines"][0][1])
        else:
            ops, height, (_x, _y, width, tall) = L._builder(plan.template)(plan, word, gloss, date_iso, credit)
            drawn = [op[2:] for op in ops if op[0] == "text" and op[1] in ("word", "gloss")]
            inks = None
            coloured = coloured and plan.device == "word"
        lines = [_line(*line) for line in drawn]
    if len(lines) - 1 > MAX_PHRASE_LINES:
        raise Unmeasurable("too_many_lines")
    part = {"template": plan.template, "centred": plan.centred, "height": round(float(height), 2),
            "photo_width": width, "photo_height": tall, "lines": {"word": lines[0], "phrase": lines[1:]}, "ink": inks}
    return part, (facts.colour if coloured else None)
