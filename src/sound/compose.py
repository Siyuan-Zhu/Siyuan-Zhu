"""The composition of a night: every layout that its photograph and its words allow, and the one that a fixed rule picks.

A night's page is the whole photograph, the photograph from edge to edge, the photograph in the whole window (space.py), or a drawing of
the photograph with the word in it, under it or in a free place (drawn.py). candidates() makes every one of them that is possible;
fixed_choice() picks one by a rule that does not look at the picture; record() says what was possible and what was picked, and why.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from src.sound import drawn
from src.sound.cast import cast, is_night
from src.sound.edition import JAMENDO_HOST, Night
from src.sound.engrave import MAX_BYTES
from src.sound.listen_page import DRAWN_LAYOUTS, SealedFiles, SiteReport, accepted_nights, fits_a_phone, read_drawn
from src.sound.moves import lift, read_move
from src.sound.moves import refused as not_there
from src.sound.scene import SCENES, Dress, phone_letters, read_dress, reads_on, runs_out_in_the_dark, takes_scene, worn
from src.sound.space import ACROSS, APART, BRIGHT, LIGHT, OFF_MIDDLE, PLAIN_MIDDLE, UNSEEN, PhotoFacts, allowed, apart, arrangement, composition, place_and_side, takes_light
from src.sound.tab_icon import icons, read_icon

# The drawn layouts as drawn.py names them, in the order that they are made in, with the folder that each one is made in.
DRAWN = {"in the sky": "sky", "left free": "free", "inside": "inside", "under": "under"}
# The ones that put the word in the picture: the fixed rule takes the first of these that was made, else the drawing under it.
IN_THE_PICTURE = ("drawn: in the sky", "drawn: left free", "drawn: inside")
# The pages that no rule ever takes: somebody looked at the night and chose one of them.
BY_NAME_ONLY = tuple(f"space: {space}" for space in (LIGHT, *OFF_MIDDLE))
NOT_POSSIBLE = "is not possible here"
# What the picture itself says against a drawing (engrave.NoDrawing and breaks_marks): the night is whole and keeps its photograph spaces.
# Any other reason is a fault of the file or the machine, and stops the build.
PICTURE_SAYS_NO = frozenset({"one_tone", "noise", "no_strokes", "ink_too_light", "ink_too_dark", "colour_too_flat", "drawing_too_big", "too_small"})
SPACE_REASONS = {
    "whole": "the whole photograph, the way back that every night has",
    "edge": "the photograph from edge to edge: nothing of the night is lost",
    "window": "the photograph in the whole window: nothing of the night is lost",
    "aside": "the words in a column at the left of the whole photograph",
    "facing": "the words in a column at the right of the whole photograph",
    ACROSS: "the word over the whole width, the whole photograph under it at the right",
    LIGHT: "the whole photograph, with its own light on the page under it",
    "spine": "the photograph as high as the window, the word upright in its dark side",
    "corner": "the whole photograph at the top right, the word from the ground into it",
    "room": "the photograph fills the window and its light runs out where the words stand",
}


# What a night could have and doesn't get as long as something is wrong with it: why it rests, and what brings it back. A line goes when that has happened, in a change of its own.
_REBUILT = "it's built anew from what the photograph shows, and somebody who didn't build it passes it"
RESTING = {
    "space: aside": ("the words only stand beside the photograph, and nothing in the picture asks for it", _REBUILT),
    "space: facing": ("the words only stand beside the photograph, and nothing in the picture asks for it", _REBUILT),
    "space: across": ("the word runs over the whole width whatever the photograph shows", _REBUILT),
    "space: corner": ("on a very wide screen its left side is left over", "it holds together there too, and somebody who didn't build it passes it"),
    "space: light": ("on most dark nights its ground looks dirty", "its ground is mended, and somebody who didn't mend it passes it on dark nights"),
}
# For so many nights a layout that a visitor would call the same page doesn't come back. The plain one, a whole picture with the words under it, can come once a week.
RESTS, MIDDLE_RESTS = 3, 7


@dataclass(frozen=True)
class Candidate:
    """One page that a night could have. files is the folder of the drawing for a drawn page, else None."""

    name: str
    files: Path | None
    reason: str


def candidates(night: Night, photograph: bytes, facts: PhotoFacts | None, folder: Path, with_light: bool = False,
               dress: Dress | None = None) -> list[Candidate]:
    """Every layout that this night allows. Each drawn layout is made in its own folder inside folder; a space needs no file. With with_light
    the pages of BY_NAME_ONLY are there too, as far as they suit the night: the photograph's light needs a mostly dark photograph, a scene its dress."""
    if not drawn.can_shape():
        raise ValueError("the letters cannot be measured on this machine (raqm is missing), so the drawn layouts cannot be asked")
    found = []
    for kind, short in DRAWN.items():
        (folder / short).mkdir(parents=True, exist_ok=True)
        made = drawn.draw_night(photograph, night, folder / short, kind)
        if made.kind == kind and fits_a_phone(night, vars(made), facts or UNSEEN):
            found.append(Candidate(f"drawn: {kind}", folder / short, made.reason))
            continue
        shutil.rmtree(folder / short, ignore_errors=True)
        if not (made.kind == kind or made.reason.endswith(NOT_POSSIBLE) or made.reason in PICTURE_SAYS_NO):  # draw_night gives the photograph for a fault too
            raise ValueError(f"the drawing of {kind} failed ({made.reason}): the build stops and no layout is hidden")
    spaces = list(allowed(night, facts))
    if with_light and takes_light(night) and is_night(photograph):
        spaces.append(LIGHT)
    if with_light:
        spaces += apart(night)
        dressed, hearts = worn(night, dress), facts.heart if facts else None
        inks = dressed.colours["dark"]
        word, small = inks["word"] or inks["ink"], (inks["ink"], inks["quiet"])
        spaces += [scene for scene in SCENES if takes_scene(dressed, scene, hearts, facts.keep if facts else None)
                   and reads_on(photograph, scene, word, small, phone_letters(dressed, facts.keep) if scene == "spine" else ())
                   and (scene != "room" or runs_out_in_the_dark(photograph))]
    return found + [Candidate(f"space: {space}", None, SPACE_REASONS[space]) for space in spaces]


def fixed_choice(found: list[Candidate], window_first: bool = False) -> Candidate:
    """The rule for a night with music and a night without: the drawing that puts the word in the picture (in the sky, then left free, then
    inside), else the drawing with the word under it, else the photograph from edge to edge when it is allowed, else the whole photograph.
    With window_first the photograph in the whole window comes before all of them when it is allowed; without it that page is never taken.
    The pages of BY_NAME_ONLY are taken by a choice that names them, never by this rule."""
    by_name = {each.name: each for each in found}
    for name in (*(["space: window"] if window_first else []), *IN_THE_PICTURE, "drawn: under", "space: edge", "space: whole"):
        if name in by_name:
            return by_name[name]
    raise ValueError("no candidate that the fixed rule can take")


def fallback(night: Night, found: Iterable[Candidate], lately: Sequence[str | None]) -> Candidate | None:
    """The settled layout for a night whose own page didn't come about. found is every candidate, with the light and the scenes, and lately holds what the last pages were to a visitor (space.composition),
    the newest first; the nightly run doesn't ask it yet. Of what neither rests nor was just seen it's the one that was away longest, and of several the first that puts the word in the picture. None when nothing is left."""
    def seen(each: Candidate) -> str:
        return str(composition(_marks_of(night, each)))

    def away(each: Candidate) -> int:
        return lately.index(seen(each)) if seen(each) in lately else len(lately)

    free = [each for each in found if each.name not in RESTING and seen(each) not in lately[:MIDDLE_RESTS if seen(each) == PLAIN_MIDDLE else RESTS]]
    return max(free, key=lambda each: (away(each), "under it" not in seen(each)), default=None)


def _marks_of(night: Night, each: Candidate) -> dict[str, str]:
    """The marks by which a visitor would know this page, before it is built."""
    kind, name = each.name.split(": ")
    return {"drawing": DRAWN_LAYOUTS[name]} if kind == "drawn" else {"space": name, **dict(zip(("place", "side"), place_and_side(night, name)))}


def arrangement_of(night: Night, each: Candidate) -> str:
    """Where a reader would find the words on this page, before it is built."""
    return arrangement(_marks_of(night, each))


def unlike(night: Night, found: list[Candidate], before: str | None) -> list[Candidate]:
    """The pages that the fixed rule may take after a page with the arrangement before: the ones with another arrangement, or all of them when the
    rule has no other to take."""
    others = [each for each in found if arrangement_of(night, each) != before]
    return others if any(each.name not in ("space: window", *BY_NAME_ONLY) for each in others) else found


def fixed_reason(pick: Candidate, music: bool) -> str:
    where = "with music" if music else "without music"
    return f"the fixed rule {where}: {pick.reason}"


def record_of(found: list[Candidate], pick: Candidate, reason: str) -> dict[str, object]:
    """Every candidate and the pick with its reason, ready for JSON. A drawing is named by its folder's name, never by its path."""
    return {"candidates": [{"name": each.name, "files": each.files.name if each.files else None, "reason": each.reason} for each in found],
            "pick": pick.name, "reason": reason}


def is_inside(folder: Path, site: Path) -> bool:
    """Whether folder is site or lies in it, also where the disk ignores the case of letters: the existing ancestors are compared by what they are
    (os.path.samefile), and the names below the last existing one by case when the disk ignores it."""
    def anchor(path: Path) -> Path:
        return next(each for each in (path, *path.parents) if each.exists())

    def ignores_case(path: Path) -> bool:
        """Probed with a name that has letters; a folder that cannot be written falls back to the nearest ancestor named with letters; with none, the disk
        counts as case-blind (the side that refuses more)."""
        if path.is_dir():
            try:
                with tempfile.NamedTemporaryFile(dir=path, prefix=".probe-", suffix=".tmp") as probe:
                    name = Path(probe.name)
                    return (name.parent / name.name.swapcase()).exists()
            except OSError:
                pass
        for each in (path, *path.parents):
            swapped = each.parent / each.name.swapcase()
            if each.name.swapcase() != each.name and swapped.exists():
                return os.path.samefile(each, swapped)
            if each.name.swapcase() != each.name:
                return False
        return True

    root = anchor(site)
    tail = site.relative_to(root).parts
    for ancestor in (anchor(folder), *anchor(folder).parents):
        if not os.path.samefile(ancestor, root):
            continue
        below = folder.relative_to(ancestor).parts
        fold = str.casefold if ignores_case(root) else str
        return tuple(map(fold, below[:len(tail)])) == tuple(map(fold, tail))
    return False


def has_music(night: Night) -> bool:
    """Whether the night's page plays a piece: the same test that build_site makes."""
    return bool(night.piece) and not (night.audio and urlsplit(night.audio).netloc != JAMENDO_HOST)


def dress_beside(path: Path) -> Dress | None:
    """The dress that somebody chose for the night, in the file with the facts of its photograph ("dress")."""
    try:
        return read_dress(json.loads(path.read_text("utf-8")).get("dress")) if path.is_file() else None
    except (OSError, ValueError, AttributeError, RecursionError) as fault:
        raise ValueError(f"the dress in {path.name} is not right: {fault}") from fault


def read_facts(path: Path) -> PhotoFacts | None:
    """What was seen in a photograph, from DATE.json; None when there is no file. A file that is not right refuses the build."""
    if not path.is_file():
        return None
    try:
        given = json.loads(path.read_text("utf-8"))
        moves = (read_move(given["moves"]) or BRIGHT) if "moves" in given else None
        if moves and "focus" not in given:   # somebody named what moves and nothing else
            return replace(UNSEEN, moves=moves)
        if "icon" in given and not {"focus", "keep", "tones"} & set(given):   # or what the icon shows, and nothing of the photograph
            return None
        return PhotoFacts(tuple(given["focus"]), tuple(tuple(box) for box in given["keep"]), tuple(given["tones"]),
                          tuple(tuple(box) for box in given.get("heart", ())), tuple(given["home"]) if given.get("home") else None,
                          moves=moves)
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as fault:
        raise ValueError(f"the facts of the photograph in {path.name} are not right: {fault}") from fault


@dataclass
class Composed:
    """What build_site takes, and the record of every night's choice (by date)."""

    drawings: dict[str, SealedFiles] = field(default_factory=dict)
    spaces: dict[str, str] = field(default_factory=dict)
    facts: dict[str, PhotoFacts] = field(default_factory=dict)
    choices: dict[str, dict[str, object]] = field(default_factory=dict)
    casts: dict[str, bytes] = field(default_factory=dict)
    icons: dict[str, dict[int, bytes]] = field(default_factory=dict)
    dresses: dict[str, Dress] = field(default_factory=dict)


def _picks(asked: Iterable[str]) -> tuple[dict[str, str], str | None]:
    """--pick values: DATE=NAME for one night, NAME alone for all nights."""
    by_date, every = {}, None
    for value in asked:
        if match := re.fullmatch(r"(\d{4}-\d\d-\d\d)=(.+)", value):
            if match[1] in by_date:
                raise ValueError(f"--pick names {match[1]} twice")
            by_date[match[1]] = match[2]
        elif every is not None:
            raise ValueError("--pick names a candidate for every night twice")
        else:
            every = value
    return by_date, every


def read_photograph(path: Path, date: str) -> bytes:
    """The bytes of a photograph, read once, after its size is checked against what the drawing takes. A file that cannot be read is a ValueError."""
    try:
        with path.open("rb") as stream:
            if os.fstat(stream.fileno()).st_size > MAX_BYTES:
                raise ValueError(f"{date}: the photograph is too big (more than {MAX_BYTES} bytes)")
            data = stream.read(MAX_BYTES + 1)
    except OSError as fault:
        raise ValueError(f"{date}: the photograph cannot be read ({fault.strerror or type(fault).__name__})") from fault
    if len(data) > MAX_BYTES:
        raise ValueError(f"{date}: the photograph is too big (more than {MAX_BYTES} bytes)")
    return data


def marks_of(path: Path | None, date: str, photograph: bytes) -> tuple[PhotoFacts | None, Dress | None]:
    """What somebody saw in the photograph and the dress that they chose, from the night's file; a light that the pixels do not bear out is dropped."""
    facts, dress = (read_facts(path), dress_beside(path)) if path else (None, None)
    if facts and facts.moves:
        facts = replace(facts, lift=lift(photograph))
    if facts and hasattr(facts.moves, "kind") and (why := not_there(photograph, facts.moves)):
        print(f"{date}: the {facts.moves.kind} that was named is not in the photograph ({why}): what is bright follows the piece", file=sys.stderr)
        facts = replace(facts, moves=BRIGHT)
    return facts, dress


def take(composed: Composed, date: str, night: Night, pick: Candidate, photograph: bytes, facts: PhotoFacts | None, dress: Dress | None) -> None:
    """Put one candidate into composed as the page of its night: what build_site needs for it."""
    if pick.files:
        if (given := read_drawn(date, pick.files)) is None:
            raise ValueError(f"{date}: the drawing of {pick.name} cannot be read")
        composed.drawings[date] = given
        composed.facts[date] = facts or UNSEEN
    else:
        composed.spaces[date] = pick.name.removeprefix("space: ")
        if composed.spaces[date] == LIGHT:
            try:
                composed.casts[date] = cast(photograph, night.colours["dark"])
            except ValueError as fault:  # build_site gives such a night the whole photograph
                print(f"no light for {date}: {fault}", file=sys.stderr)
        if facts:
            composed.facts[date] = facts
        if composed.spaces[date] in (*APART, "edge"):
            composed.facts[date] = replace(facts or UNSEEN, dark=is_night(photograph))
        if dress:
            composed.dresses[date] = dress


def compose_nights(records: Iterable[object], plates: Path, photographs: Path, fact_folder: Path | None, work: Path, asked: Iterable[str] = (),
                   window_first: bool = False, with_light: bool = False, before: str | None = None) -> Composed:
    """Make the candidates of every night that has a photograph in photographs (DATE.jpg, DATE.jpeg or DATE.webp) and pick one for each. A night
    without a photograph is left as it is, the photograph page. before is the arrangement of the page that was up last: the rule takes another one
    when it can. Raises ValueError when the choice cannot be made as asked.

    The nights are the ones that build_site builds (accepted_nights, with the plates folder): a record that build_site leaves out never counts,
    and the first record of a date that passes is the one that is composed. Each drawn layout is made in its own folder inside work. build_site
    makes one temporary folder beside --out while it builds and removes it at the end; it exists only during the build (accepted)."""
    if not photographs.is_dir():
        raise ValueError(f"the photographs folder {photographs} is not there")
    if fact_folder is not None and not fact_folder.is_dir():
        raise ValueError(f"the facts folder {fact_folder} is not there")
    by_date, every = _picks(asked)
    composed, seen, used = Composed(), set(), False
    nights, _ = accepted_nights(records, plates)  # build_site leaves the others out and says why
    for date in sorted(nights):
        night = nights[date]
        date = str(date)
        path = next((path for ending in ("jpg", "jpeg", "webp") if (path := photographs / f"{date}.{ending}").is_file()), None)
        if path is None:
            print(f"no photograph for {date}: its page stays the photograph page", file=sys.stderr)
            continue
        seen.add(date)
        photograph = read_photograph(path, date)
        facts, dress = marks_of(fact_folder / f"{date}.json" if fact_folder else None, date, photograph)
        try:
            found = candidates(night, photograph, facts, work / date, with_light, dress)
        except OSError as fault:
            raise ValueError(f"{date}: the candidates cannot be made in {work} ({fault.strerror or type(fault).__name__})") from fault
        music, name = has_music(night), by_date.get(date, every)
        used = used or (every is not None and date not in by_date)
        if name is None:
            pick = fixed_choice(unlike(night, found, before), window_first)
            why = fixed_reason(pick, music)
        else:
            pick = next((each for each in found if each.name == name), None)
            if pick is None:
                raise refused("not_possible", f"{date} has no candidate named {name!r}; it has: {', '.join(each.name for each in found)}")
            if dress and name.removeprefix("space: ") not in SCENES:
                raise refused("dress_without_scene", f"{date}: only a scene wears a dress, and {name!r} is none")
            why = f"named by --pick: {pick.reason}"
        take(composed, date, night, pick, photograph, facts, dress)
        composed.icons[date], said = _icons(night, photograph, facts, dress, fact_folder / f"{date}.json" if fact_folder else None)
        composed.choices[date] = record_of(found, pick, why) | {"icon": said}
    if every is not None and not used:
        raise ValueError(f"--pick {every!r} was used by no night: none has a record and a photograph here that is not named by its own DATE=")
    if unknown := sorted(set(by_date) - seen):
        raise ValueError(f"--pick names {', '.join(unknown)}, which has no record and photograph here")
    return composed


def _icons(night: Night, photograph: bytes, facts: PhotoFacts | None, dress: Dress | None, path: Path | None) -> tuple[dict[int, bytes], str]:
    """The night's icon (tab_icon.py), as the file with its choice asks for it, and one word for the log. Whatever goes wrong here, the night has its page,
    with the site's own sign."""
    try:
        given = json.loads(path.read_text("utf-8")).get("icon") if path and path.is_file() else None
        if given is None:
            return {}, "not chosen"
        icon = read_icon(given)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return {}, "the file is not right"
    try:
        theme = worn(night, dress).colours["dark"] if dress else night.colours["dark" if is_night(photograph) else "light"]
        made = icons(photograph, icon, facts, (theme["bg"], theme["ink"]))
    except Exception:
        return {}, "failed"
    return made, icon.finish if made else "no subject reads at 16 px"


def refused(code: str, why: str) -> ValueError:
    """An error with a short code, which the page job may print in its public log."""
    error = ValueError(why)
    error.code = code
    return error


def fell_back(pick: str, page: Mapping[str, object]) -> bool:
    """Whether the built page is the whole photograph in place of the drawing or the layout that was picked."""
    if (space := pick.removeprefix("space: ")) in (LIGHT, *OFF_MIDDLE):
        return page.get("space") != space
    return pick.startswith("drawn") and page.get("template") == "photograph"


def write_choices(folder: Path, choices: dict[str, dict[str, object]], report: SiteReport) -> None:
    """The choices of the nights that build_site built, in folder (private, beside the drawings): never in the site. A night whose
    drawing or layout was picked but whose page took the whole photograph is marked "fell back". Written whole, also when it is empty (so that
    an old file never stays): a temporary name in the same folder, flushed to disk, then a rename."""
    kept = {}
    for date in report.nights:
        if date not in choices:
            continue
        kept[date] = dict(choices[date])
        if fell_back(str(kept[date]["pick"]), report.pictures.get(date, {})):
            kept[date]["fell back"] = True
    folder.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=".choices-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(kept, indent=1, sort_keys=True))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, folder / "choices.json")
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
