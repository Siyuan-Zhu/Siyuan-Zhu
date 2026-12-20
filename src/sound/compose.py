"""The composition of a night: every layout that its photograph and its words allow, and the one that a fixed rule picks.

A night's page is the whole photograph, the photograph from edge to edge, the photograph in the whole window (space.py), or a drawing of
the photograph with the word in it, under it or in a free place (drawn.py). candidates() makes every one of them that is possible;
fixed_choice() picks one by a rule that does not look at the picture; record() says what was possible and what was picked, and why.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Iterable
from urllib.parse import urlsplit

from src.sound import drawn
from src.sound.edition import JAMENDO_HOST, Night
from src.sound.engrave import MAX_BYTES, Engraver
from src.sound.listen_page import SealedFiles, SiteReport, accepted_nights, read_drawn
from src.sound.space import PhotoFacts, allowed

# The drawn layouts as drawn.py names them, in the order of the fixed rule, with the folder that each one is made in.
DRAWN = {"in the sky": "sky", "left free": "free", "inside": "inside", "under": "under"}
# The ones that put the word in the picture: the fixed rule takes the first of these that was made.
IN_THE_PICTURE = ("drawn: in the sky", "drawn: left free", "drawn: inside")
NOT_POSSIBLE = "is not possible here"
# Every reason that engrave.py can give for a photograph that gets no drawing (NoDrawing and breaks_marks; engrave.REASONS lists them) is in
# exactly one of these two sets: tests/test_engrave_classes.py reads engrave.py and fails for a reason that has no class.
# The drawing step failed and the photograph is fine: the picture says no (one_tone, noise, no_strokes, ink_too_light, ink_too_dark,
# colour_too_flat, too_small), or the drawing met a limit of its own (drawing_too_big for its output; too_large and file_too_big for the pixels and
# bytes it takes in; too_slow, too_much_memory and child_died for the time and memory it is given). The night is whole and keeps its photograph spaces.
# (read_photograph refuses a file over MAX_BYTES before any drawing, so in a compose run file_too_big is only the class of that limit in engrave.py.)
DRAWING_FAILED = frozenset({"one_tone", "noise", "no_strokes", "ink_too_light", "ink_too_dark", "colour_too_flat", "drawing_too_big", "too_small",
                            "too_large", "file_too_big", "too_slow", "too_much_memory", "child_died"})
# The photograph file itself cannot be read: a space layout would show a broken picture too, so the build stops.
PHOTOGRAPH_BROKEN = frozenset({"damaged", "not_a_picture"})
# The name that the drawing failures had before the two sets.
PICTURE_SAYS_NO = DRAWING_FAILED
SPACE_REASONS = {
    "whole": "the whole photograph, the way back that every night has",
    "edge": "the photograph from edge to edge: nothing of the night is lost",
    "window": "the photograph in the whole window: nothing of the night is lost",
}


class Stop(ValueError):
    """A refusal that stops the build. code is its short name for the line that the job's report reads (listen_page.refuse)."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code


def code_of(reason: str) -> str:
    """A reason as a code of a-z, 0-9, underscore and hyphen, at most 40 characters (a class name such as OSError becomes oserror)."""
    return re.sub(r"[^a-z0-9_-]+", "_", reason.lower()).strip("_")[:40] or "unknown"


@dataclass(frozen=True)
class Candidate:
    """One page that a night could have. files is the folder of the drawing for a drawn page, else None."""

    name: str
    files: Path | None
    reason: str


def candidates(night: Night, photograph: bytes, facts: PhotoFacts | None, folder: Path, failures: list[str] | None = None) -> list[Candidate]:
    """Every layout that this night allows. Each drawn layout is made in its own folder inside folder; a space needs no file.
    failures, when given, gets the reasons (DRAWING_FAILED) for which a drawn layout fell back, each once."""
    if not drawn.can_shape():
        raise Stop("no_raqm", "the letters cannot be measured on this machine (raqm is missing), so the drawn layouts cannot be asked")
    found, failed, engraver = [], [], Engraver(photograph)  # one engraving for the night: every layout that passes is made from it
    for kind, short in DRAWN.items():
        (folder / short).mkdir(parents=True, exist_ok=True)
        made = drawn.draw_night(photograph, night, folder / short, kind, engraver)
        if made.kind == kind:
            found.append(Candidate(f"drawn: {kind}", folder / short, made.reason))
            continue
        shutil.rmtree(folder / short, ignore_errors=True)
        if made.reason.endswith(NOT_POSSIBLE):
            continue
        if made.reason in DRAWING_FAILED:
            if made.reason not in failed:
                failed.append(made.reason)
        elif made.reason in PHOTOGRAPH_BROKEN:
            raise Stop(made.reason, f"the drawing of {kind} failed ({made.reason}): the photograph file is broken, so a photograph layout would show it broken too: the build stops")
        else:  # draw_night gives the photograph for any fault, and a reason that no set names is not guessed at
            raise Stop(code_of(made.reason), f"the drawing of {kind} failed ({made.reason}): the build stops and no layout is hidden")
    for reason in failed:
        print(f"fallback: {night.date} drawing fell back to photograph, reason: {reason}", file=sys.stderr)
    if failures is not None:
        failures.extend(failed)
    return found + [Candidate(f"space: {space}", None, SPACE_REASONS[space]) for space in allowed(night, facts)]


def fixed_choice(found: list[Candidate], music: bool) -> Candidate:
    """The rule until the art director is proven. With music: the drawing that puts the word in the picture (in the sky, then left free,
    then inside). Else, or when there is none: the photograph from edge to edge when it is allowed, else the whole photograph.
    A drawing under the picture and the whole window are made and kept, but this rule never takes them."""
    by_name = {each.name: each for each in found}
    order = (*IN_THE_PICTURE, "space: edge", "space: whole") if music else ("space: edge", "space: whole")
    for name in order:
        if name in by_name:
            return by_name[name]
    raise Stop("no_candidate", "no candidate that the fixed rule can take")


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


def read_facts(path: Path) -> PhotoFacts | None:
    """What was seen in a photograph, from DATE.json; None when there is no file. A file that is not right refuses the build."""
    if not path.is_file():
        return None
    try:
        given = json.loads(path.read_text("utf-8"))
        return PhotoFacts(tuple(given["focus"]), tuple(tuple(box) for box in given["keep"]), tuple(given["tones"]))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as fault:
        raise Stop("facts_not_right", f"the facts of the photograph in {path.name} are not right: {fault}") from fault


@dataclass
class Composed:
    """What build_site takes, and the record of every night's choice (by date)."""

    drawings: dict[str, SealedFiles] = field(default_factory=dict)
    spaces: dict[str, str] = field(default_factory=dict)
    facts: dict[str, PhotoFacts] = field(default_factory=dict)
    choices: dict[str, dict[str, object]] = field(default_factory=dict)
    drawn: int = 0  # the nights that have a drawn layout
    fell_back: dict[str, int] = field(default_factory=dict)  # the nights that have none because the drawing failed, by reason

    def summary(self) -> str:
        """One line for the report of the night: how many nights were drawn and how many fell back, and for which reasons."""
        total = sum(self.fell_back.values())
        why = ", ".join(f"{reason}={count}" for reason, count in sorted(self.fell_back.items()))
        return f"drawings: {self.drawn} drawn, {total} fell back" + (f" ({why})" if why else "")


def _picks(asked: Iterable[str]) -> tuple[dict[str, str], str | None]:
    """--pick values: DATE=NAME for one night, NAME alone for all nights."""
    by_date, every = {}, None
    for value in asked:
        if match := re.fullmatch(r"(\d{4}-\d\d-\d\d)=(.+)", value):
            if match[1] in by_date:
                raise Stop("pick_twice", f"--pick names {match[1]} twice")
            by_date[match[1]] = match[2]
        elif every is not None:
            raise Stop("pick_twice", "--pick names a candidate for every night twice")
        else:
            every = value
    return by_date, every


def read_photograph(path: Path, date: str) -> bytes:
    """The bytes of a photograph, read once, after its size is checked against what the drawing takes. A file that cannot be read is a ValueError."""
    try:
        with path.open("rb") as stream:
            if os.fstat(stream.fileno()).st_size > MAX_BYTES:
                raise Stop("photograph_too_big", f"{date}: the photograph is too big (more than {MAX_BYTES} bytes)")
            data = stream.read(MAX_BYTES + 1)
    except OSError as fault:
        raise Stop("photograph_unreadable", f"{date}: the photograph cannot be read ({fault.strerror or type(fault).__name__})") from fault
    if len(data) > MAX_BYTES:
        raise Stop("photograph_too_big", f"{date}: the photograph is too big (more than {MAX_BYTES} bytes)")
    return data


def compose_nights(records: Iterable[object], plates: Path, photographs: Path, fact_folder: Path | None, work: Path, asked: Iterable[str] = ()) -> Composed:
    """Make the candidates of every night that has a photograph in photographs (DATE.jpg, DATE.jpeg or DATE.webp) and pick one for each. A night
    without a photograph is left as it is, the photograph page. Raises ValueError when the choice cannot be made as asked.

    The nights are the ones that build_site builds (accepted_nights, with the plates folder): a record that build_site leaves out never counts,
    and the first record of a date that passes is the one that is composed. Each drawn layout is made in its own folder inside work. build_site
    makes one temporary folder beside --out while it builds and removes it at the end; it exists only during the build (accepted)."""
    if not photographs.is_dir():
        raise Stop("folder_missing", f"the photographs folder {photographs} is not there")
    if fact_folder is not None and not fact_folder.is_dir():
        raise Stop("folder_missing", f"the facts folder {fact_folder} is not there")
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
        facts = read_facts(fact_folder / f"{date}.json") if fact_folder else None
        photograph = read_photograph(path, date)
        try:
            failures: list[str] = []
            found = candidates(night, photograph, facts, work / date, failures)
        except OSError as fault:
            raise Stop("candidates_unwritable", f"{date}: the candidates cannot be made in {work} ({fault.strerror or type(fault).__name__})") from fault
        if any(each.files for each in found):
            composed.drawn += 1
        elif failures:
            composed.fell_back[failures[0]] = composed.fell_back.get(failures[0], 0) + 1
        music, name = has_music(night), by_date.get(date, every)
        used = used or (every is not None and date not in by_date)
        if name is None:
            pick = fixed_choice(found, music)
            why = fixed_reason(pick, music)
        else:
            pick = next((each for each in found if each.name == name), None)
            if pick is None:
                raise Stop("pick_unknown", f"{date} has no candidate named {name!r}; it has: {', '.join(each.name for each in found)}")
            why = f"named by --pick: {pick.reason}"
        if pick.files:
            if (given := read_drawn(date, pick.files)) is None:
                raise Stop("drawing_unreadable", f"{date}: the drawing of {pick.name} cannot be read")
            composed.drawings[date] = given
        else:
            composed.spaces[date] = pick.name.removeprefix("space: ")
            if facts:
                composed.facts[date] = facts
        composed.choices[date] = record_of(found, pick, why)
    if every is not None and not used:
        raise Stop("pick_unused", f"--pick {every!r} was used by no night: none has a record and a photograph here that is not named by its own DATE=")
    if unknown := sorted(set(by_date) - seen):
        raise Stop("pick_unknown_night", f"--pick names {', '.join(unknown)}, which has no record and photograph here")
    return composed


def write_choices(folder: Path, choices: dict[str, dict[str, object]], report: SiteReport) -> None:
    """The choices of the nights that build_site built, in folder (private, beside the drawings): never in the site. A night whose drawing was
    picked but whose page took the photograph is marked "fell back". Written whole, also when it is empty (so that an old file never stays):
    a temporary name in the same folder, flushed to disk, then a rename."""
    kept = {}
    for date in report.nights:
        if date not in choices:
            continue
        kept[date] = dict(choices[date])
        if str(kept[date]["pick"]).startswith("drawn") and report.pictures.get(date, {}).get("template") == "photograph":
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
