"""Make the first public page ready: four sealed folders, or one line that says why not. Never uploads anything.

  make_first.py build DATE --branch BRANCH (--track TRIAL.json --facts FACTS.json | --no-music) --out OUT [--record FILE | --half FILE]
                [--photograph FILE | --drawings DIR | --compose PHOTO [--photo-facts FILE] | --layout NAME [--photo-facts FILE]] [--live] [--hidden-track [--keep-hidden]]
                [--hidden-path PATH] [--main REF] [--repo PATH]
  make_first.py facts PHOTO OUT [--repo PATH]    writes the JSON that --photo-facts reads, from the photograph alone; or says that it is not sure
  make_first.py doctor [--public [--hidden-path PATH]] [--repo PATH]    one line for each thing the build needs: OK, or FIX with the way to mend it; exit 2 if one is missing
  make_first.py touch FOLDER              gives every file the present time; directly before each verify and upload
  make_first.py verify OUT NAME SEAL
  make_first.py listen DATE --out DIR [--main REF] [--repo PATH]
                the night's music record with its panel's pick (soundtrack_measured_replay:DATE, or the rerun that stands for it) to
                DIR/TRIAL.json and DIR/FACTS.json for build without --live. The take-downs are read first. One line, its last:
                exit 3 "waiting: no music record", "waiting: music not final" or "waiting: no panel"; exit 0 "quiet: ..." or "music: TRACK, ...",
                with what is known of its recording (recording_now);
                exit 4 "error: CODE"

PAGE is the night with its music, QUIET the same night without it. HIDDEN and HIDDEN-QUIET are the same pair for a drawn page with
invented words and a generated picture, under a path that nobody can guess. It plays a tone of ours, or with --hidden-track the trial's
track from its source. With --keep-hidden come two more: PAGE-AND-HIDDEN and QUIET-AND-HIDDEN, which are PAGE and QUIET with the hidden page
still at its address. OUT/SEALS.json holds the seal of each folder and what it was made from.

--photograph FILE is the night's photograph without lettering: the branch draws it for PAGE and QUIET. --drawings DIR takes a finished drawing.
When the drawing's own checks refuse the photograph, the night gets the photograph page and the build prints one line for each of PAGE and QUIET:
"fallback: NAME drawing fell back to photograph, reason: CODE". The same holds when the drawing is too slow, runs out of memory, dies or meets its own
input limits (too_slow, too_much_memory, child_died, too_large, file_too_big). A broken photograph (damaged, not_a_picture) or a fault of the build
(OSError, KeyError, ...) stops the build.
Both lines have a fixed shape. In the composed line the reason is the pick's own reason, lower case, from a-z 0-9 space comma colon underscore hyphen, at
most 80 characters. CODE is from a-z 0-9 underscore hyphen, at most 40 characters.
--compose PHOTO is the night's photograph for the branch's own choice of page (compose.py, as listen_page --photographs): for PAGE with its music
and for QUIET without it, the drawing that puts the word in the picture, else the drawing under the picture, else a space, by the fixed rule. --photo-facts FILE gives what was seen in it.
Each page says what was chosen: "composed: NAME PICK (REASON)", and what became of its icon: "icon: NAME WORDS". --compose takes none of --photograph, --drawings and --layout.
--pick NAME with --compose takes that page in place of the rule's, by the name that "composed" prints ("space: light", "drawn: under"), and
--pick composed takes the page that --photo-facts FILE holds under "page". A night that does not allow it is refused.
--unlike PLACE with --compose is where the page before had its words, as space.arrangement says it ("under, centre"): the rule takes a page that
has them elsewhere, when it has one.

TRIAL.json is what "replay_music_choice.py export" writes. It holds the track number and the title, and neither the maker, the
licence nor the address. Those stand in FACTS.json: {"piece": ..., "recording": ...} in the form of data/soundtrack.json and
data/soundtrack_recording.json. With --live the tool asks Jamendo for them once, through the branch's own check, and writes FACTS.json;
the client id comes from JAMENDO_CLIENT_ID or from ~/.config/egm-sound/jamendo_client_id, and is never shown or written. Without --live
nothing here can open a connection, and with it nothing can after Jamendo's answer.

The night's record is data/listen/DATE.json of main, or --record (the same form), or --half (the private record listen:DATE). Each is held
against the public feed and the plates against the manifest that main had on that night.
"""
import argparse
import contextlib
from collections.abc import Mapping
import datetime
import hashlib
import inspect
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
from unittest import mock
from urllib.parse import urlsplit

from folders import SITE, WITH_HIDDEN, Refused, checked, code_of, files, run_tool, seal_of

HERE = Path(__file__).resolve().parent
PLACEHOLDER = HERE / "placeholder/index.html"
TONE = HERE / "tone.m4a"
CLIENT_ID = Path("~/.config/egm-sound/jamendo_client_id").expanduser()
REPO = Path(__file__).resolve().parents[2]  # the checkout this tool lives in; --repo overrides
HOSTS = {"readmeproject.app", "github.com", "unsplash.com", "images.unsplash.com", "www.jamendo.com", "prod-1.storage.jamendo.com", "commons.wikimedia.org",
         "upload.wikimedia.org", "creativecommons.org", "scripts.sil.org", "www.w3.org"}
NEEDED = {"piece": ("date", "word", "title", "credit", "maker", "licence", "licence_url", "source", "url"),
          "recording": ("date", "url", "stream_url", "seconds", "loudness")}
INVENTED = "2030-01-01"
RAQM_FIX = ("the letters cannot be measured here: the library libraqm is missing "
            "(macOS: start with DYLD_LIBRARY_PATH=/opt/homebrew/lib; Debian or Ubuntu: apt install libraqm0)")
HIDDEN_SHAPE = re.compile(r"[0-9a-f]{32}")
COMPOSED = "composed"   # the pick of a night whose file holds the whole page
NO_ICON = "no subject reads at 16 px"   # as compose._icons says it
NO_COLOUR = "almost no colour in it"  # drawn.choose_layout: the one reason besides compose.PICTURE_SAYS_NO that the picture itself gives
# The drawing was too slow, ran out of memory, died, or met its own input limits (engrave.py: MAX_PIXELS and MAX_BYTES). None of these stops the build.
# This becomes compose.DRAWING_FAILED when the engrave-classes PR merges.
DRAWING_FAILED = frozenset({"too_slow", "too_much_memory", "child_died", "too_large", "file_too_big"})
LIMIT = 400_000  # SPEC-final-common.md: the page without photograph and music


def no_network() -> None:
    """From here on this process cannot open a connection, whatever code it runs."""
    def hook(event: str, _: tuple) -> None:
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise Refused("the network is closed without --live")
    sys.addaudithook(hook)


def git(repo: Path, *words: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repo), *words], capture_output=True)
    if done.returncode:
        raise Refused(f"git {words[0]} {words[-1]}: not found")
    return done.stdout


def read_json(path: Path, what: str) -> object:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise Refused(f"{what} is missing or is not JSON") from None


# What the night is made from


def chosen_row(rows: object, day: str) -> dict:
    found = [row for row in rows if isinstance(row, dict) and row.get("date") == day] if isinstance(rows, list) else []
    if len(found) != 1:
        raise Refused(f"the trial holds {'no row' if not found else 'two rows'} for {day}")
    row = found[0]
    if row.get("invented"):
        raise Refused("this row of the trial is an invented day")
    if row.get("reason") != "chosen":
        raise Refused(f"the trial ended without a chosen piece ({row.get('reason')})")
    for name in ("track_id", "title"):
        if not row.get(name):
            raise Refused(f"missing in the trial: {name}")
    return row


def take_client_id() -> None:
    """Put the client id where the branch's code looks for it. It is in no message and no file of ours."""
    if not os.environ.get("JAMENDO_CLIENT_ID", "").strip():
        try:
            os.environ["JAMENDO_CLIENT_ID"] = CLIENT_ID.read_text("utf-8").strip()
        except (OSError, ValueError):
            raise Refused("--live finds no client id for Jamendo") from None


def ask_jamendo(row: dict, day: str, word: str, taken_down: tuple[set, set] = (set(), set())) -> dict:
    """The facts of the track from Jamendo, in the form of the facts file. The caller writes the file, once all its checks have passed.
    taken_down is the marks of withdrawn.checked, which a night that goes out by itself gives."""
    from src.sound import checks, jamendo
    try:
        client = jamendo.client_from_environment()
        why = checks.judge_track({"id": row["track_id"], "title": row["title"], "maker_id": row.get("maker_id")}, client, set(), set(), taken_down)
        if why:
            raise Refused(f"the live check refuses the track: {why}")
        piece, recording = checks.public_files(day, word, client.live_track(str(row["track_id"])))
    except (jamendo.JamendoError, ValueError, TypeError) as error:
        raise Refused(f"Jamendo gave no usable track ({type(error).__name__})") from None
    return {"piece": piece, "recording": recording}


def music_of(facts: object, row: dict, day: str, word: str) -> tuple[dict, dict]:
    from src.sound import catalogue
    from src.zeitgeist import soundtrack
    for part, names in NEEDED.items():
        for name in names:
            if not isinstance(facts, dict) or not isinstance(facts.get(part), dict) or facts[part].get(name) in (None, ""):
                raise Refused(f"missing in the facts: {part}.{name}")
    piece, recording = facts["piece"], facts["recording"]
    if piece["licence_url"] not in (catalogue.LICENCES if piece["source"] == "Jamendo" else soundtrack.LICENCES.values()):
        raise Refused("the licence is not on the list")
    if soundtrack.LICENCES.get(piece["licence"]) != piece["licence_url"]:
        raise Refused("the licence and its address do not belong together")
    try:
        piece, recording = soundtrack.validate_piece(piece), soundtrack.validate_recording(recording)
    except ValueError as error:
        raise Refused(f"the facts of the music: {error}") from None
    if piece["url"].rpartition("/")[2] != str(row["track_id"]) or recording["url"] != piece["url"]:
        raise Refused("the facts are of another track than the trial chose")
    if catalogue.title_key(piece["title"]) != catalogue.title_key(row["title"]):
        raise Refused("the facts have another title than the trial chose")
    if {piece["date"], recording["date"]} != {day} or piece["word"] != word:
        raise Refused("the facts are of another day or another word")
    return piece, {"address": recording["stream_url"], "seconds": recording["seconds"], "shape": [round(value / 100, 2) for value in recording["loudness"]]}


class _Store:
    """The private store as the join reads it: the night's half, and a choice that ended without a piece. The music is added afterwards."""

    def __init__(self, day: str, half: object) -> None:
        # An empty list of take-downs, counted as the list's reader asks: the lead reads the real list before each upload.
        self.count = {"run_id": "withdrawn_count", "kind": "take_down_count", "count": 0, "ids": [], "at": "2026-12-19T00:00:00+00:00"}
        self.records = {f"listen:{day}": half, f"soundtrack:{day}": {"kind": "soundtrack", "date": day, "reason": "none_fits"}, "withdrawn_count": self.count}

    def load_run_record(self, name: str) -> object:
        return self.records.get(name)

    def load_run_records(self, **_: object) -> list:
        return [self.count]


def night_record(options: argparse.Namespace, day: str, root: Path) -> tuple[dict, Path]:
    """The night's record without music, and the folder with its two plates."""
    from src.sound import handover
    feed = json.loads(git(options.repo, "show", f"{options.main}:{handover.FEED_PATH}"))
    entry = next((entry for entry in feed["entries"] if entry.get("date") == day), None)
    if entry is None:
        raise Refused(f"main's feed has no edition of {day}")
    listen = root / handover.FOLDER
    listen.mkdir(parents=True)
    if options.record is None and git(options.repo, "ls-tree", options.main, "--", f"{handover.FOLDER}/{day}.json"):
        for name in (f"{day}.json", f"{day}.webp", f"{day}-dark.webp"):
            (listen / name).write_bytes(git(options.repo, "show", f"{options.main}:{handover.FOLDER}/{name}"))
        record = read_json(listen / f"{day}.json", "main's record")
    else:
        lay_out_the_night(options, day, entry, feed, root)
        if options.record:
            record = read_json(options.record, "the record")
            for source, ending in handover.PLATES:
                shutil.copyfile(root / source, listen / f"{day}{ending}.webp")
        elif options.half:
            answer = handover.join(day, _Store(day, read_json(options.half, "the half")), root)
            if not isinstance(answer, list):
                raise Refused(f"the half gives no record: {answer}")
            record = read_json(listen / f"{day}.json", "the record")
        else:
            raise Refused(f"main has no record of {day}; give --record or --half")
    try:
        handover.check_record(record)
    except ValueError as error:
        raise Refused(f"the record: {error}") from None
    if record["date"] != day or record["publication_id"] != entry.get("publication_id") or handover.record_values(record) != handover.feed_values(entry):
        raise Refused("the record does not say what main's feed says of this edition")
    if "ixid=" not in record["photo"]["src"]:
        raise Refused("the photograph's address has no ixid")
    if [record["plates"][name] for name in ("light", "dark")] != [hashlib.sha256((listen / f"{day}{ending}.webp").read_bytes()).hexdigest() for ending in ("", "-dark")]:
        raise Refused("the record names other plates than main had on that night")
    return record, listen


def lay_out_the_night(options: argparse.Namespace, day: str, entry: dict, feed: dict, root: Path) -> None:
    """The files of main as they were when this edition came out, which is what the join reads."""
    from src.sound import handover
    for commit in git(options.repo, "log", "--format=%H", options.main, "--", handover.MANIFEST_PATH).decode().split():
        raw = git(options.repo, "show", f"{commit}:{handover.MANIFEST_PATH}")
        manifest = json.loads(raw)
        if (manifest.get("date"), manifest.get("publication_id")) == (day, entry.get("publication_id")):
            break
    else:
        raise Refused(f"main's history has no plates of {day}")
    for name in (handover.FEED_PATH, handover.MANIFEST_PATH, *(source for source, _ in handover.PLATES)):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / handover.MANIFEST_PATH).write_bytes(raw)
    (root / handover.FEED_PATH).write_text(json.dumps({"entries": [each for each in feed["entries"] if each.get("date", "") <= day]}), "utf-8")
    for source, _ in handover.PLATES:
        plate = git(options.repo, "show", f"{commit}:{source}")
        if hashlib.sha256(plate).hexdigest() != manifest["files"].get(source):
            raise Refused("a plate is not the one that its manifest names")
        (root / source).write_bytes(plate)


# The folders


def draw(photograph: bytes, record: dict, folder: Path) -> str | None:
    """The branch's own drawing of a photograph for this night, into folder. When the drawing's own checks refuse the photograph, no file is
    written and the answer is the reason (the night has its photograph page); else None."""
    try:
        from src.sound import drawn
    except ImportError:
        raise Refused("this branch cannot draw a page") from None
    from src.sound import handover
    from src.sound.compose import PICTURE_SAYS_NO
    if not drawn.can_shape():
        raise Refused(RAQM_FIX)
    folder.mkdir()
    layout = drawn.draw_night(photograph, handover.check_record(record), folder)
    if layout.kind != "photograph":
        return None
    # draw_night turns every exception into this layout, so the reason tells a fall back from a fault.
    if layout.reason not in PICTURE_SAYS_NO | DRAWING_FAILED | {NO_COLOUR}:
        raise Refused(f"the drawing failed ({layout.reason}): the build stops and the photograph page is not taken in its place", layout.reason)
    return layout.reason


def builder_options(options: argparse.Namespace, record: dict, root: Path) -> tuple[dict, dict]:
    """What the branch's builder takes for a page with a drawing or with another layout, and what to tell of it: {"fallback": reason} when
    the drawing gave way to the photograph."""
    from src.sound import listen_page
    takes, more, notes, day = inspect.signature(listen_page.build_site).parameters, {}, {}, record["date"]
    drawings = options.drawings
    if options.photograph:
        drawings = root / "drawings"
        try:
            notes["fallback"] = draw(options.photograph.read_bytes(), record, drawings)
        except OSError:
            raise Refused("the photograph is missing") from None
        if notes["fallback"]:
            drawings = None
    if drawings:
        if not hasattr(listen_page, "read_drawn"):
            raise Refused("this branch cannot build a drawn page")
        drawn = listen_page.read_drawn(day, drawings)
        if drawn is None:
            raise Refused("the drawing of the night is missing or cannot be read")
        more["templates"] = {day: drawn}
    if options.layout:
        if "spaces" not in takes:
            raise Refused("this branch has no layouts to choose from")
        more["spaces"] = {day: options.layout}
        if options.photo_facts:
            from src.sound.compose import read_facts
            try:
                given = read_facts(options.photo_facts)
            except ValueError as error:
                raise Refused(f"the facts of the photograph: {error}") from None
            if given is None:
                raise Refused("the facts of the photograph are missing")
            more["facts"] = {day: given}
    return more, notes


def place_photograph(options: argparse.Namespace, day: str, root: Path) -> tuple[Path, Path | None]:
    """The night's photograph as photographs/DATE.ENDING and its facts, if given, as facts/DATE.json: the two folders that compose reads."""
    ending = options.compose.suffix.lower()
    if ending not in (".jpg", ".jpeg", ".webp"):
        raise Refused("--compose takes a photograph as a jpg, jpeg or webp file")
    photographs, folder = root / "photographs", None
    photographs.mkdir()
    try:
        shutil.copyfile(options.compose, photographs / f"{day}{ending}")
        if options.photo_facts:
            folder = root / "facts"
            folder.mkdir()
            shutil.copyfile(options.photo_facts, folder / f"{day}.json")
    except OSError:
        raise Refused("the photograph or its facts are missing") from None
    return photographs, folder


@contextlib.contextmanager
def drawing_failures_fall_back():
    """compose.candidates stops the build on a drawing that is too slow, out of memory or dead; inside this block those reasons are what the picture says,
    and the night keeps its spaces. Goes when compose.DRAWING_FAILED is there (the engrave-classes PR)."""
    from src.sound import compose
    with mock.patch.object(compose, "PICTURE_SAYS_NO", compose.PICTURE_SAYS_NO | DRAWING_FAILED):
        yield


def composed_options(record: dict, plates: Path, photographs: Path, facts: Path | None, work: Path, pick: str | None = None,
                     before: str | None = None) -> tuple[dict, dict]:
    """What listen_page --photographs gives build_site for this night, by compose.compose_nights, and the choice that it made."""
    from src.sound import drawn
    from src.sound.compose import compose_nights
    if not drawn.can_shape():
        raise Refused(RAQM_FIX)
    asked = {"asked": [f"{record['date']}={pick}"], "with_light": True} if pick else {"before": before} if before else {}
    try:
        with drawing_failures_fall_back():
            found = compose_nights([record], plates, photographs, facts, work, **asked)
    except ValueError as error:
        raise Refused(f"the composition refuses the night: {error}", getattr(error, "code", "compose")) from None
    if record["date"] not in found.choices:
        raise Refused("the composition made no choice for the night")
    more = {"templates": found.drawings, "spaces": found.spaces, "facts": found.facts, "icons": found.icons}
    return more | ({"casts": found.casts, "dresses": found.dresses} if pick else {}), {"composed": found.choices[record["date"]]}


def from_file(record: dict, plates: Path, photograph: Path, file: Path) -> tuple[dict, dict]:
    """The page that is composed in the night's own file, under "page" (src/site_publish/composition.py), as build_site takes it."""
    from src.site_publish import parts
    from src.site_publish.composition import read
    from src.site_publish.night_page import icon_of, page_of
    from src.sound import drawn
    from src.sound.listen_page import accepted_nights
    if not drawn.can_shape():
        raise Refused(RAQM_FIX)
    nights, left_out = accepted_nights([record], plates)
    if left_out:
        raise Refused(f"the builder leaves the night out: {left_out}")
    data = photograph.read_bytes()
    try:
        page = read(json.loads(file.read_text("utf-8"))["page"])
        if why := parts.held(parts.load(), "touch", page.touch):   # it can be built, and no visitor gets it yet
            raise ValueError(f"the touch {page.touch} waits. {why}")
        composed = page_of(*nights.values(), page, data)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Refused(f"the night's file: {error}", "page_file") from None
    try:
        icon = icon_of(page, data)
        said = page.finish if icon else NO_ICON
    except Exception:   # as in compose._icons: whatever goes wrong with the icon, the night has its page
        icon, said = {}, "failed"
    more = {"pages": {record["date"]: composed}, "icons": {record["date"]: icon}}
    return more, {"composed": {"pick": COMPOSED, "candidates": [], "icon": said}}


def pages_made(options: argparse.Namespace, record: dict, plates: Path, root: Path, names: tuple[str, ...]) -> dict[str, tuple[dict, dict]]:
    """For each page to build (PAGE with its music, QUIET without it): what the builder takes and what to tell of it. Composed, the two
    pages are chosen apart, as the fixed rule has one choice with music and another without it."""
    if not options.compose:
        plan = builder_options(options, record, root)
        return {name: plan for name in names}
    records = {name: record if name == "PAGE" else record | {"piece": None, "recording": None} for name in names}
    if options.pick == COMPOSED:
        return {name: from_file(each, plates, options.compose, options.photo_facts) for name, each in records.items()}
    photographs, facts = place_photograph(options, record["date"], root)
    return {name: composed_options(each, plates, photographs, facts, root / f"candidates-{name}", options.pick, options.unlike) for name, each in records.items()}


def build(record: dict, plates: Path, out: Path, quiet: bool, more: dict, composed: bool = False) -> dict:
    from src.sound.listen_page import build_site
    if missing := {"without_music", *more} - set(inspect.signature(build_site).parameters):
        raise Refused(f"this branch's builder is too old: it does not know {', '.join(sorted(missing))}")
    try:
        report = build_site([record], plates, out, without_music=[record["date"]] if quiet else (), **more)
    except ValueError as error:
        raise Refused(f"the builder refuses the night: {error}") from None
    if report.left_out or report.nights != [record["date"]]:
        raise Refused(f"the builder left the night out: {report.left_out}")
    picture = report.pictures[record["date"]]
    # After compose only "missing" is a fall back; any other reason means that a drawing just made was not taken.
    if more.get("templates") and picture.get("reason") and not (composed and picture["reason"] == "missing"):
        raise Refused(f"the builder did not take the drawing: {picture['reason']}")
    if more.get("spaces") and picture.get("space") != more["spaces"][record["date"]]:
        raise Refused(f"the builder did not take the layout: it gave {picture.get('space')}")
    shown = {name: picture.get(name) for name in ("template", "space", "bytes", "disk_bytes")}
    if composed and more.get("templates") and picture.get("reason"):
        shown["fallback"] = picture["reason"]
    return shown


def page_notes(name: str, notes: dict, picture: dict) -> list[str]:
    """The lines that tell of a page's choice: what compose chose, and that the drawing gave way to the photograph, with the drawing's reason."""
    lines = []
    if choice := notes.get("composed"):
        own = next((each["reason"] for each in choice["candidates"] if each["name"] == choice["pick"]), "")
        why = re.sub(r"[^a-z0-9 ,:_-]+", " ", own.lower()).strip()[:80].strip()
        lines.append(f"composed: {name} {choice['pick']}" + (f" ({why})" if why else ""))
        if "icon" in choice:
            lines.append(f"icon: {name} {choice['icon']}")
    if reason := notes.get("fallback") or picture.get("fallback"):
        lines.append(f"fallback: {name} drawing fell back to photograph, reason: {code_of(reason, 'unknown')}")
    return lines


def generated_picture() -> bytes:
    """Hills under a low sun, made of numbers only. It has the forms and the soft tones that a drawing needs."""
    import numpy as np
    from PIL import Image
    y, x = np.mgrid[0:800, 0:1200] / 800
    ridge = .62 + .12 * np.sin(x * 4.2) + .05 * np.sin(x * 11 + 1)
    sky = np.stack([.95 - .35 * y, .62 - .1 * y, .42 + .35 * y], -1)
    hills = np.stack([.12 + .125 * np.sin(x * 9 + y * 14) ** 2, .28 + .2 * np.sin(x * 7 - y * 20) ** 2, .25 + .1 * x], -1)
    sun = np.clip(1 - np.hypot(x - 1.05, y - .4) / .12, 0, 1)[..., None]
    grain = np.random.default_rng(1).normal(0, .012, (800, 1200, 3))
    picture, out = np.clip(np.where((y > ridge)[..., None], hills, sky + sun * .5) + grain, 0, 1), io.BytesIO()
    Image.fromarray((picture * 255).astype("uint8")).save(out, "WEBP", quality=90)
    return out.getvalue()


def invented_night(root: Path) -> tuple[dict, Path, dict]:
    """The branch's own invented edition, with two plates of plain shapes, and its drawing for the builder."""
    from PIL import Image, ImageDraw
    from src.sound import listen_page
    from tests import listen_records
    record, plates = listen_records.night("S1_PLATE", INVENTED), root / "invented"
    plates.mkdir()
    for theme, ending, ground, shape in (("light", "", "#d8cdbd", "#8a7560"), ("dark", "-dark", "#2a2622", "#b59b78")):
        picture = Image.new("RGB", (1200, 1004), ground)
        ImageDraw.Draw(picture).ellipse((380, 200, 820, 640), fill=shape)
        picture.save(plates / f"{INVENTED}{ending}.webp", "WEBP", quality=80)
        record["plates"][theme] = hashlib.sha256((plates / f"{INVENTED}{ending}.webp").read_bytes()).hexdigest()
    record["recording"]["seconds"] = 10
    photograph = generated_picture()
    (plates / "photograph.webp").write_bytes(photograph)
    if reason := draw(photograph, record, root / "invented-drawing"):
        raise Refused(f"the photograph gives no drawing: {reason}")
    return record, plates, {"templates": {INVENTED: listen_page.read_drawn(INVENTED, root / "invented-drawing")}}


def hide(folder: Path, path: str, photograph: Path, quiet: bool, track: dict | None) -> None:
    """Turn a built site into the hidden test page: its own path, our own picture, and our own tone with no name or address of anybody.
    With track, the record's piece and recording, the page keeps that piece with its whole credit and plays it from its source."""
    page = (folder / INVENTED / "index.html").read_text("utf-8")
    page = re.sub(r'<img src="https://images\.unsplash\.com/[^"]*"( srcset="[^"]*")?( sizes="[^"]*")?', f'<img src="/{path}/photograph.webp"', page)
    kept = {SITE + f"/{INVENTED}/"}
    if track:
        kept |= {track["piece"]["url"], track["piece"]["licence_url"]}
    else:
        page = re.sub(r'(<audio [^>]*src=")[^"]*"', rf'\g<1>/{path}/tone.m4a"', page).replace("Jamendo", "Example")
    page = re.sub(r'href="(https://[^"]*)"', lambda link: link[0] if link[1] in kept else 'href="https://example.com/"', page)
    page = page.replace(f"/{INVENTED}/", f"/{path}/").replace("Unsplash", "Example")
    note = folder / "privacy/index.html"  # it names the companies on purpose; its way back leads to nobody's account
    if note.is_file():
        note.write_text(re.sub(rf'href="https://(?!{re.escape(urlsplit(SITE).netloc)}/)[^"]*"', 'href="https://example.com/"', note.read_text("utf-8")), "utf-8")
    (folder / INVENTED).rename(folder / path)
    (folder / path / "index.html").write_text(page, "utf-8")
    shutil.copyfile(photograph, folder / path / "photograph.webp")
    if not quiet and not track:
        shutil.copyfile(TONE, folder / path / "tone.m4a")
    shutil.copyfile(PLACEHOLDER, folder / "index.html")
    rules = (folder / ".htaccess").read_text("utf-8")
    rules = re.sub(r"img-src [^;]*;", "img-src 'self';", rules)
    if not track:
        rules = re.sub(r"media-src [^;]*;", "media-src 'none';" if quiet else "media-src 'self';", rules)
    rules = rules.replace('  Header always set X-Content-Type-Options', '  Header always set X-Robots-Tag "noindex, nofollow"\n  Header always set X-Content-Type-Options', 1)
    (folder / ".htaccess").write_text(rules, "utf-8")
    piece = track["piece"] if track else {}
    music = f"Music: {piece['title']}, {piece['credit']} {piece['maker']}, {piece['licence']} {piece['licence_url']}\n  {piece['source']}: {piece['url']}\n" if track else ""
    (folder / "LICENCES.txt").write_text(f"A test page with invented words and a drawn picture.\n{music}Typefaces: SIL Open Font License 1.1, texts in /fonts/.\n", "utf-8")


def keep_hidden(made: Path, path: str) -> None:
    """PAGE and QUIET once more, each with the hidden page of its kind at its address and the files that this page loads."""
    for name, source in (("PAGE", "HIDDEN"), ("QUIET", "HIDDEN-QUIET")):
        both = made / (name + WITH_HIDDEN)
        shutil.copytree(made / name, both)
        shutil.copytree(made / source / path, both / path)
        for file in (made / source / "a").iterdir():  # named by their content, so the same name is the same file
            shutil.copyfile(file, both / "a" / file.name)


# The checks of a made folder


def private_strings(row: dict) -> set[str]:
    """Every longer text of the trial's row that is not the title itself."""
    found: set[str] = set()

    def walk(value: object) -> None:
        for part in value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ():
            walk(part)
        if isinstance(value, str) and len(value) >= 12:
            found.add(value)
    walk({name: value for name, value in row.items() if name not in {"title", "date"}})
    return {text for text in found if text.casefold() != str(row["title"]).casefold()}


def private_words(environ: Mapping[str, str]) -> list[str]:
    """The words that no page may hold, from the file that PRIVATE_WORDS_FILE names. No file, no check, and so no build."""
    name = (environ.get("PRIVATE_WORDS_FILE") or "").strip()
    if not name:
        raise Refused("PRIVATE_WORDS_FILE is not set: the build cannot check the pages for private words without the file")
    try:
        lines = Path(name).read_text("utf-8").splitlines()
    except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
        raise Refused("PRIVATE_WORDS_FILE names a file that cannot be read") from None
    words = [line.strip().casefold() for line in lines if line.strip() and not line.startswith("#")]
    if not words:
        raise Refused("PRIVATE_WORDS_FILE holds no word: the check would pass anything")
    return words


def hidden_path(flag: str | None, environ: Mapping[str, str]) -> str:
    """The hidden test page's path: --hidden-path, else SITE_HIDDEN_PATH, else a new one made at random. Never shown when it is wrong."""
    path = flag or (environ.get("SITE_HIDDEN_PATH") or "").strip() or secrets.token_hex(16)
    if not HIDDEN_SHAPE.fullmatch(path):
        raise Refused("the hidden path is not one of an earlier build: 32 characters of 0-9 and a-f", "hidden_path")
    return path


def check_texts(found: dict[str, bytes], hosts: set[str], strings: set[str]) -> None:
    from html import unescape
    from src.zeitgeist.soundtrack import private_text
    words = private_words(os.environ)
    for name, raw in found.items():
        if name.endswith((".webp", ".png", ".woff2", ".bin", ".m4a")) or name.startswith("fonts/"):
            continue
        text = raw.decode("utf-8")
        plain = " ".join(unescape(re.sub(r"<[^>]+>", "", text)).split()).casefold()
        if private_text(text, handles=False) or any(word in text.casefold() for word in words):
            raise Refused(f"a private word in {name}", "private_word")
        if any(" ".join(string.split()).casefold() in plain or string in unescape(text) for string in strings):
            raise Refused(f"a private text of the trial in {name}", "private_text")
        for host in re.findall(r"(?i)(?:https?:|(?<=[\"'(=\s]))//([\w.~%:@-]+)", text):
            if host not in hosts:
                raise Refused(f"an address of another host in {name}: {host}", "other_host")


# How a page and its list of credits write a song's title or maker: as an attribute, as an element of its own, in quotes, as a line. The bare word is not
# enough: a song may be called "Home", and the page's own text and code hold that word too.
CREDITED = ('"{}"', ">{}<", "“{}”", "  {}\n")


def check_music(page: dict[str, bytes], quiet: dict[str, bytes], record: dict) -> None:
    """All of the credit stands on the page with music, and nothing of it on the page without."""
    from html import escape
    piece, name = record["piece"], f"{record['date']}/index.html"
    html = page[name].decode("utf-8")
    for text in (piece["title"], piece["maker"], piece["source"], piece["licence"], piece["url"], piece["licence_url"], record["recording"]["address"]):
        if escape(text) not in html:
            raise Refused(f"the page does not show: {text}", "credit_missing")
    own = " ".join((record["word"], record["phrase"], record["photo"]["name"]))
    by_maker = (f">{piece['credit']} {{}}<", f"  {piece['credit']} {{}}, ")
    named = {form.format(each) for text, forms in ((piece["title"], CREDITED), (piece["maker"], CREDITED + by_maker)) if text not in own
             for each in (text, escape(text)) for form in forms}
    bare = ["<audio", "data-seconds", urlsplit(record["recording"]["address"]).netloc, piece["url"], *([] if piece["source"] in own else [piece["source"]])]
    for path in (name, "index.html", "LICENCES.txt", ".htaccess"):
        text = quiet[path].decode("utf-8")
        for gone in bare:
            if gone.casefold() in text.casefold():
                raise Refused(f"the page without music still holds: {gone}", "credit_left")
        if any(each in text for each in named):
            raise Refused("the page without music still holds: the title or the maker", "credit_left")


# The privacy page's lines, one after another, with and without music.
NOTES = {True: "Page · Hostinger Photograph · Unsplash Music · Jamendo Each sees your IP address. The site counts nothing.",
         False: "Page · Hostinger Photograph · Unsplash Each sees your IP address. The site counts nothing."}


def note_on(found: dict[str, bytes], day: str, music: bool) -> bool:
    """A page with music links to /privacy/ (Jamendo API terms 3.1), and that page says the note that is true for it."""
    from html import unescape
    notes = [NOTES[True], NOTES[False]]
    said = " ".join(unescape(re.sub(r"<[^>]+>", " ", found.get("privacy/index.html", b"").decode("utf-8"))).split())
    return (not music or 'href="/privacy/' in found[f"{day}/index.html"].decode("utf-8")) and notes[0 if music else 1] in said


def make(options: argparse.Namespace) -> str:
    day, out = options.date, options.out.resolve()
    if out.exists():
        raise Refused("the out folder is there already")
    if options.keep_hidden and not options.hidden_track:
        raise Refused("--keep-hidden needs --hidden-track: the rules of PAGE let no tone of ours play")
    private_words(os.environ)
    path = hidden_path(options.hidden_path, os.environ)
    given = bool(options.hidden_path or (os.environ.get("SITE_HIDDEN_PATH") or "").strip())
    if options.photograph and options.drawings:
        raise Refused("--photograph or --drawings, not both")
    if options.compose and (options.photograph or options.drawings or options.layout):
        raise Refused("--compose chooses the page itself: not together with --photograph, --drawings or --layout")
    if options.pick and not options.compose:
        raise Refused("--pick needs --compose")
    if options.pick == COMPOSED and not options.photo_facts:
        raise Refused("--pick composed needs --photo-facts, the file with the page")
    if options.unlike and (options.pick or not options.compose):
        raise Refused("--unlike needs --compose, and a page that is named by --pick stands")
    if options.no_music and (options.track or options.facts or options.live or options.hidden_track or options.keep_hidden):
        raise Refused("--no-music takes no --track, --facts, --live, --hidden-track or --keep-hidden")
    if not options.no_music and not (options.track and options.facts):
        raise Refused("a night with music needs --track and --facts; a night without music is --no-music")
    if options.live and options.facts.exists():
        raise Refused("--live writes the facts file, and it is there already")
    out.parent.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["git", "-C", str(out.parent), "rev-parse", "--git-dir"], capture_output=True).returncode == 0:
        raise Refused("the out folder would lie in a git checkout")
    if not options.live:
        no_network()
    commit = git(options.repo, "rev-parse", "--verify", f"{options.branch}^{{commit}}").decode().strip()
    row = None if options.no_music else chosen_row(read_json(options.track, "the trial"), day)
    work = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        tree, root, made = work / "tree", work / "night", work / "made"
        for folder in (tree, root, made):
            folder.mkdir()
        # The commit itself, not a worktree: somebody may be at work there.
        with tarfile.open(fileobj=io.BytesIO(git(options.repo, "archive", commit, "src", "tests/listen_records.py"))) as tar:
            tar.extractall(tree, filter="data")
        sys.path.insert(0, str(tree))
        sys.dont_write_bytecode = True
        record, plates = night_record(options, day, root)
        if options.live:
            take_client_id()
            asked = ask_jamendo(row, day, record["word"])
            no_network()
        piece = recording = None
        if not options.no_music:
            piece, recording = music_of(asked if options.live else read_json(options.facts, "the facts file"), row, day, record["word"])
            record |= {"piece": piece, "recording": recording}
        from src.sound import handover
        try:
            record = handover.public_record(record)
            handover.check_record(record)
        except ValueError as error:
            raise Refused(f"the record with its recording: {error}") from None
        pages = pages_made(options, record, plates, root, ("QUIET",) if options.no_music else ("PAGE", "QUIET"))
        # Without music there is no PAGE: QUIET is the night's page.
        pictures = {name: build(record, plates, made / name, name == "QUIET", more, bool(options.compose)) for name, (more, _) in pages.items()}
        picture = pictures["QUIET" if options.no_music else "PAGE"]
        said = [line for name, (_, notes) in pages.items() for line in page_notes(name, notes, pictures[name])]
        invented, invented_plates, invented_drawing = invented_night(root)
        track = {"piece": {**piece, "date": INVENTED, "word": invented["word"]}, "recording": record["recording"]} if options.hidden_track else None
        for name, quiet in (("HIDDEN-QUIET", True),) if options.no_music else (("HIDDEN", False), ("HIDDEN-QUIET", True)):
            build(invented | (track or {}), invented_plates, made / name, quiet, invented_drawing)
            hide(made / name, path, invented_plates / "photograph.webp", quiet, None if quiet else track)
        if options.keep_hidden:
            keep_hidden(made, path)
        found, strings = {folder.name: files(folder) for folder in made.iterdir()}, private_strings(row) if row else set()
        hidden_hosts = {"readmeproject.app", "example.com", "scripts.sil.org", "www.w3.org"}
        played = {urlsplit(address).netloc for address in (piece["url"], piece["licence_url"], recording["address"])} if track else set()
        for name, each in found.items():
            check_texts(each, {"HIDDEN": hidden_hosts | played, "HIDDEN-QUIET": hidden_hosts}.get(name, HOSTS | {"example.com"} if name.endswith(WITH_HIDDEN) else HOSTS), strings)
        if not options.no_music:
            check_music(found["PAGE"], found["QUIET"], record)
        facts = {"date": day, "word": record["word"], "commit": commit, "main": git(options.repo, "rev-parse", options.main).decode().strip(),
                 "made_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "picture": picture, "pictures": pictures, "photograph": record["photo"]["src"], "note_on_page": True if options.no_music else note_on(found["PAGE"], day, True) and note_on(found["QUIET"], day, False),
                 "hidden": path, "hidden_track": bool(track), "music": None if options.no_music else {**{name: piece[name] for name in ("title", "maker", "licence", "licence_url", "source", "url")}, "address": recording["address"]},
                 "seals": {name: seal_of(each) for name, each in sorted(found.items())}}
        (made / "SEALS.json").write_text(json.dumps(facts, ensure_ascii=False, indent=1), "utf-8")
        for name in facts["seals"]:
            checked(made, name)
        if options.live:
            options.facts.write_text(json.dumps(asked, ensure_ascii=False, indent=1), "utf-8")
        made.chmod(0o700)
        made.rename(out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    lines = [f"{name} {seal}" for name, seal in facts["seals"].items()]
    lines.append("hidden address: set (not shown)" if given else "hidden address: new (not from the setting)")
    lines.append(f"the hidden page plays {'the real track' if facts['hidden_track'] else 'a tone'}")
    # A branch from before the count as sent gives only bytes, and those are its size on disk.
    on_disk = picture["bytes"] if picture.get("disk_bytes") is None else picture["disk_bytes"]
    lines.append(f"made from {commit}, page {picture['bytes'] / 1000:.0f} kB as sent ({on_disk / 1000:.0f} kB on disk) without photograph and music")
    if on_disk > LIMIT:  # the contract's number is a size on disk until the slow-line test binds the size as sent
        lines.append(f"NOT READY TO GO PUBLIC: the page is over the contract's {LIMIT // 1000} kB")
    if "/photo-0000000000000-" in facts["photograph"]:
        lines.append("NOT READY TO GO PUBLIC: the photograph's address is invented, this is a rehearsal")
    if not facts["note_on_page"]:
        lines.append("NOT READY TO GO PUBLIC: the page with music has no link to /privacy/, or that page lacks the approved note")
    return "\n".join(lines + said)


def doctor(environ: Mapping[str, str], repo: Path, public: bool, brotli_fallback=None, hidden_flag: str | None = None, fonts_dir: Path | None = None) -> tuple[list[str], int]:
    """One line for each thing that a build needs: "OK name: ..." or "FIX name: how to mend it". Exit code 2 when a needed thing is missing.
    Plain: the machine only (letters, fonts, brotli, Apache). public: also SITE_HIDDEN_PATH and PRIVATE_WORDS_FILE, which a public build needs."""
    import importlib
    import platform
    lines: list[str] = []
    failed = False

    def item(name: str, good: str | None, fix: str) -> None:
        nonlocal failed
        lines.append(f"OK {name}: {good}" if good is not None else f"FIX {name}: {fix}")
        failed = failed or good is None

    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    try:
        drawn, edition = importlib.import_module("src.sound.drawn"), importlib.import_module("src.sound.edition")
    except ImportError:
        item("raqm", None, f"{repo} has no src/sound/drawn.py: give the checkout with --repo")
        item("fonts", None, f"{repo} has no src/sound/assets/fonts that the builder reads: give the checkout with --repo")
    else:
        item("raqm", "the letters can be measured" if drawn.can_shape() else None, RAQM_FIX)
        fonts = fonts_dir or importlib.import_module("src.sound.listen_page").ASSETS / "fonts"
        listed = importlib.import_module("src.sound.listen_page").ASSETS / "page.css"  # the stylesheet names the cut fonts and the whole ones
        wanted = {font[2] for font in edition.FONTS.values()} | set(re.findall(r"url\(fonts/([\w-]+\.woff2)\)", listed.read_text("utf-8")))
        missing = sorted(name for name in wanted if not (fonts / name).is_file())
        item("fonts", f"{len(wanted)} font files in src/sound/assets/fonts" if not missing else None, f"src/sound/assets/fonts lacks {', '.join(missing)}: check out the whole repository")
    import check_live
    import local_server
    brotli = check_live.find_brotli(environ.get("PATH"), check_live.BROTLI_FALLBACK if brotli_fallback is None else brotli_fallback)
    item("brotli", brotli, "install brotli (macOS: brew install brotli; Debian or Ubuntu: apt install brotli) or put it on PATH")
    binary, modules = local_server.apache_paths(environ, platform.system())
    found = os.access(binary, os.X_OK) and Path(modules).is_dir()
    item("apache", f"{binary}" if found else None,
         f"{binary} or {modules} is missing: install Apache (Debian or Ubuntu: apt install apache2) or set APACHE_BIN and APACHE_MODULES")
    if public:
        value = (hidden_flag or environ.get("SITE_HIDDEN_PATH") or "").strip()
        item("SITE_HIDDEN_PATH", "set" if HIDDEN_SHAPE.fullmatch(value) else None, "set SITE_HIDDEN_PATH (or give --hidden-path) to the 32 characters (0-9, a-f) of the hidden test page's path")
        try:
            private_words(environ)
            item("PRIVATE_WORDS_FILE", "set", "")
        except Refused as stop:
            item("PRIVATE_WORDS_FILE", None, f"{stop}; the workflow writes the file at run time and sets PRIVATE_WORDS_FILE to its path")
    return lines, 2 if failed else 0


def touch(folder: Path) -> str:
    """Give every file the present time. The host keeps old copies by the time of a file, and an upload keeps our times (OLD-COPY.md)."""
    found = files(folder)
    if "index.html" not in found:
        raise Refused(f"no site in this folder: {folder.name}")
    for name in found:
        os.utime(folder / name)
    return f"{folder.name}: {len(found)} files have the present time"


def facts(options: argparse.Namespace) -> str:
    """The facts of a photograph for --photo-facts, made by the branch's see.py. When it is not sure, nothing is written."""
    try:
        photograph = options.photo.read_bytes()
    except OSError:
        raise Refused("the photograph is missing") from None
    sys.path.insert(0, str(options.repo))
    try:
        from src.sound import see
    except ImportError:
        raise Refused("this branch cannot make the facts of a photograph") from None
    finally:
        sys.path.remove(str(options.repo))
    found = see.facts_of(photograph)
    if found is None:
        return "facts: none (not sure)"
    options.out.write_text(json.dumps({"focus": list(found.focus), "keep": [list(box) for box in found.keep], "tones": list(found.tones)}), "utf-8")
    return f"facts: {options.out}"


# listen: the night's music record to the two files that build takes

REASON = re.compile(r"[a-z][a-z0-9_]{0,40}")
# The record is saved many times while the choice goes on, and "chosen" before the last save: only the last save writes "seconds",
# and only a withdrawn source ends without it: a night that holds nothing (no edition, no archive yet) may run again under the same key.
EARLY_STOPS = ("source_withdrawn",)


def night_word(repo: Path, main: str, day: str) -> str:
    """The night's word as build holds the facts against it: from the edition's entry in main's public feed."""
    from src.sound import handover
    feed = json.loads(git(repo, "show", f"{main}:{handover.FEED_PATH}"))
    entry = next((entry for entry in feed["entries"] if entry.get("date") == day), None)
    if entry is None:
        raise Refused(f"main's feed has no edition of {day}")
    return handover.feed_values(entry)["word"]


def picked_track(record: Mapping[str, object]) -> tuple[str | None, str]:
    """The track that the night's panel left standing, or None and why there is none (src/sound/panel.py says who picked in picked_by).

    The panel's own pick counts, and where the panel could not decide the measured pick stands. Either must have passed the panel's
    checks of the night (checked_ok): a pick that nobody checked is no music."""
    by, ok = record.get("picked_by"), record.get("checked_ok")
    code = by.partition(":")[2] if isinstance(by, str) else ""
    code = code if REASON.fullmatch(code) else "other"
    if by == "panel-gemini":
        track = record.get("picked_track_id")
    elif isinstance(by, str) and by.startswith("m11:"):
        track = record.get("track_id")
    else:
        return None, f"panel {code}"
    if not track or not isinstance(ok, list) or str(track) not in map(str, ok):
        return None, f"panel {code} and an unchecked pick" if by != "panel-gemini" else "panel pick unchecked"
    return str(track), ""


def listed_row(record: Mapping[str, object], track: str, day: str, part: object) -> dict | None:
    """The trial's row for the picked track: the title and the maker's number that the choice saw. The record holds them for the measured pick; another
    pick has them in the night's own part of the candidates. None when they are nowhere: a title that cannot be compared is not played."""
    if track == str(record.get("track_id")):
        title, maker = record.get("title"), record.get("maker_id")
    else:
        rows = part.get("rows") if isinstance(part, dict) else None
        found = next((row for row in rows or () if str(row.get("track")) == track), {})
        title, maker = found.get("title"), found.get("maker")
    if not title:
        return None
    return {"date": day, "reason": "chosen", "track_id": track, "title": title, **({"maker_id": str(maker)} if maker else {})}


def write_private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(text)


def recording_now(known: object, track: str, address: str, print_of=None) -> str:
    """Whether the address gives the recording that was chosen (scripts/night_music.py know_again): the same, another, or not compared, when that night kept
    no print or the source can't be read now. It is only said, and the music stays: whether a source gives the same bytes hours later has to show first."""
    if not isinstance(known, dict) or known.get("track_id") != track:
        return "recording not compared"
    from src.sound import jamendo
    now = (print_of or jamendo.recording_print)(address)
    if now is None:
        return "recording not compared"
    return "the same recording" if now == {name: known.get(name) for name in ("bytes", "sha256")} else "another recording"


def listen(day: str, out: Path, store: object, parts: object, repo: Path, main: str) -> tuple[str, int]:
    """The last line and the exit code: 3 waiting, 0 quiet or music. With music, out holds TRIAL.json and FACTS.json."""
    from scripts import replay_by_measure
    from src.sound import candidates, withdrawn
    record = replay_by_measure.night_record(store, day)
    if record is None:
        return "waiting: no music record", 3
    if not isinstance(record, dict):
        raise TypeError("the music record is not a record")
    reason = record.get("reason")
    if type(record.get("seconds")) not in (int, float) and reason not in EARLY_STOPS:
        return "waiting: music not final", 3
    if reason != "chosen":
        return f"quiet: {reason if isinstance(reason, str) and REASON.fullmatch(reason) else 'other'}", 0
    if not record.get("track_id") or not record.get("title"):
        return "quiet: no track", 0
    if not record.get("picked_by"):
        return "waiting: no panel", 3
    track, why = picked_track(record)
    if track is None:
        return f"quiet: {why}", 0
    part = None if track == str(record.get("track_id")) else candidates.load(parts, replay_by_measure.replay_id(day, rerun=record.get("rerun") or 0))
    row = listed_row(record, track, day, part)
    if row is None:
        return "quiet: no title to compare", 0
    taken = withdrawn.checked(store)  # Unsure ends in an error: a list that may be short lets nothing out
    if taken.unread or taken.nameless:
        raise withdrawn.Unsure("take_down_without_a_name")
    row = chosen_row([row], day)
    word = night_word(repo, main, day)
    take_client_id()
    facts = ask_jamendo(row, day, word, taken.marks)
    if taken.name(day, facts.get("piece"), facts.get("recording")):
        return "quiet: taken down", 0
    music_of(facts, row, day, word)
    out.mkdir(parents=True, exist_ok=True)
    write_private(out / "TRIAL.json", json.dumps([row], ensure_ascii=False, indent=1))
    write_private(out / "FACTS.json", json.dumps(facts, ensure_ascii=False, indent=1))  # last: build without --live needs it
    return f"music: {row['track_id']}, {recording_now(record.get('recording_print'), track, facts['recording']['stream_url'])}", 0


def replay_store() -> tuple[object, object]:
    """The shared store, as replay_by_measure's export reads it, and its part with the nights' candidates; any other store is refused."""
    from scripts import choose_music, replay_by_measure
    store = replay_by_measure._firestore()
    return store, choose_music.candidate_store(store)


def listen_main(argv: list[str], store_of=None) -> int:
    """make_first.py listen: one line, its own exit code, and no status line after it. A fault is exit 4 with its class only."""
    import logging
    from contextlib import redirect_stderr, redirect_stdout
    parser = argparse.ArgumentParser(prog="make_first.py listen")
    parser.add_argument("date", type=lambda text: datetime.date.fromisoformat(text).isoformat())
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--main", default="origin/main")
    parser.add_argument("--repo", type=Path, default=REPO)
    options = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    try:
        # Library prints and log records can carry the posts or the store's text; none of it leaves this process.
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            if str(options.repo) not in sys.path:
                sys.path.append(str(options.repo))
            line, code = listen(options.date, options.out, *(store_of or replay_store)(), options.repo, options.main)
    except Exception as error:  # the class only: its text may hold what must not leave
        line, code = f"error: {type(error).__name__}", 4
    finally:
        logging.disable(logging.NOTSET)
    print(line, flush=True)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    tasks = parser.add_subparsers(dest="task", required=True)
    builds = tasks.add_parser("build")
    builds.add_argument("date", type=lambda text: datetime.date.fromisoformat(text).isoformat())
    builds.add_argument("--branch", required=True)
    builds.add_argument("--out", type=Path, required=True)
    for name in ("track", "facts"):
        builds.add_argument(f"--{name}", type=Path)
    builds.add_argument("--no-music", action="store_true", help="a night without music: QUIET and HIDDEN-QUIET only, with no trial and no facts")
    for name in ("record", "half", "photograph", "drawings", "photo-facts", "compose"):
        builds.add_argument(f"--{name}", type=Path)
    builds.add_argument("--layout")
    builds.add_argument("--pick", help="with --compose: the page to take, by its name, in place of the rule's")
    builds.add_argument("--unlike", help="with --compose: where the page before had its words, as space.arrangement says it")
    builds.add_argument("--live", action="store_true")
    builds.add_argument("--hidden-track", action="store_true", help="the hidden page plays the trial's track from its source, with its credit, in place of the tone")
    builds.add_argument("--keep-hidden", action="store_true", help="two more folders: PAGE and QUIET that keep the hidden page at its address")
    builds.add_argument("--hidden-path", help="the hidden page's path of an earlier build, so that its address stays; else a new one")
    builds.add_argument("--main", default="origin/main")
    builds.add_argument("--repo", type=Path, default=REPO)
    seen = tasks.add_parser("facts")
    seen.add_argument("photo", type=Path)
    seen.add_argument("out", type=Path)
    seen.add_argument("--repo", type=Path, default=REPO)
    checks = tasks.add_parser("doctor")
    checks.add_argument("--public", action="store_true", help="also check SITE_HIDDEN_PATH and PRIVATE_WORDS_FILE, which a public build needs")
    checks.add_argument("--hidden-path", help="with --public: the hidden path to check, in place of SITE_HIDDEN_PATH")
    checks.add_argument("--repo", type=Path, default=REPO)
    tasks.add_parser("touch").add_argument("folder", type=Path)
    verifies = tasks.add_parser("verify")
    verifies.add_argument("out", type=Path)
    verifies.add_argument("name")
    verifies.add_argument("seal")
    options = parser.parse_args()
    if options.task == "build":
        print(make(options))
    elif options.task == "facts":
        print(facts(options))
    elif options.task == "doctor":
        lines, code = doctor(os.environ, options.repo, options.public, hidden_flag=options.hidden_path)
        print("\n".join(lines))
        return code
    elif options.task == "touch":
        print(touch(options.folder))
    else:
        found, _ = checked(options.out, options.name, options.seal)
        print(f"{options.name} is as it was sealed: {len(found)} files, {sum(map(len, found.values())) / 1000:.0f} kB")
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["listen"]:  # its last line is its own: the night's job reads it
        raise SystemExit(listen_main(sys.argv[2:]))
    raise SystemExit(run_tool("make_first", main))
