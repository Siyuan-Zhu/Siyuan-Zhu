"""Tonight's two record files in one table: what stands in them, what the night's stored result says, what was taken down.

The rule for every cell: only a take-down by name, or a finished result for tonight, may change them. What is missing, cannot be
read, is not finished or does not fit is not known: it stays, and the line says so. And no stored result wins over a take-down.
The public branch is a folder here (tests/public_folder.py).
"""
from __future__ import annotations

import itertools
import json
import shutil

import pytest

from scripts import choose_music as cm
from src.sound import handover, public_state, withdrawn
from src.state_store import InMemoryStateStore
from src.zeitgeist.soundtrack import load_piece
from tests.public_folder import FolderBranch
from tests.test_choose_music import DAY, live, seed
from tests.test_sound_join_wiring import PAGE, PAGE_FILES, listening_root

BEFORE = "2026-12-18"
WORD = "Lantern"
# Who made the music that stands in the files, that of the night before, that of the page, and that of the stored result.
HELD, OLD, PAGES_OWN, NEW = "Held Maker", "Old Maker", "Page Maker", "New Maker"
TRACKS = {HELD: "1000011", OLD: "1000012", PAGES_OWN: "1000013", NEW: "1000014"}


def music(maker, day=DAY, word=WORD):
    return cm.build_files(day, cm.Edition(word, "A light kept for whoever comes late.", []), live(TRACKS[maker], title=f"Title of {maker}", maker=maker))


OURS, YESTERDAY, OTHER_WORD = music(HELD), music(OLD, BEFORE), music(OLD, word="Harbour")
NO_FILE, SPOILT = None, "{"
# What stands in the two files, and what that is: nothing, the music of tonight, a whole pair of another night or word, or no pair.
FILES = {
    "no files": ((NO_FILE, NO_FILE), "nothing"),
    "tonight's": (OURS, "ours"),
    "yesterday's": (YESTERDAY, "another"),
    "of another word": (OTHER_WORD, "another"),
    "no piece": ((NO_FILE, OURS[1]), "half_a_piece"),
    "no recording": ((OURS[0], NO_FILE), "half_a_piece"),
    "yesterday's without a recording": ((YESTERDAY[0], NO_FILE), "half_a_piece"),
    "a spoilt piece": ((SPOILT, OURS[1]), "half_a_piece"),
    "a spoilt recording": ((OURS[0], SPOILT), "half_a_piece"),
    "both spoilt": ((SPOILT, SPOILT), "half_a_piece"),
    "the recording is yesterday's": ((OURS[0], YESTERDAY[1]), "not_a_pair"),
    "the piece is yesterday's": ((YESTERDAY[0], OURS[1]), "not_a_pair"),
    "a recording without its seconds": ((OURS[0], {name: value for name, value in OURS[1].items() if name != "seconds"}), "not_a_pair"),
    "a recording of another track": ((OURS[0], {**OURS[1], "url": YESTERDAY[1]["url"]}), "not_a_pair"),
    "a piece with a key too many": (({**OURS[0], "more": 1}, OURS[1]), "not_a_pair"),
}


def result(reason, pair=None):
    return {"kind": "soundtrack", "date": DAY, "reason": reason, **(dict(zip(("piece", "recording"), pair)) if pair else {})}


# The stored result of tonight, and what it says: not known, no music, or a piece.
RESULTS = {
    "absent": (None, "not known"),
    "started": (result("started"), "not known"),
    "without a reason": ({"kind": "soundtrack", "date": DAY}, "not known"),
    "with a number as its reason": (result(5), "not known"),
    "with a list as its reason": (result(["none_fits"]), "not known"),
    "a piece for another word": (result("chosen", music(NEW, word="Harbour")), "not known"),
    "a piece that the cleaning took out": (result("chosen"), "not known"),
    "a piece without its recording": (result("chosen", (music(NEW)[0], None)), "not known"),
    "ended without music": (result("none_fits"), "no music"),
    "ended before any call": (result("model_files"), "no music"),
    "ended with another word": (result("a_new_ending"), "no music"),
    "a piece": (result("chosen", music(NEW)), "piece"),
}


def of_maker(maker):
    return {"kind": "music_withdrawn", "names": "maker", "maker": maker}, lambda facts: facts.get("maker") == maker


def of_track(maker):
    page = f"https://www.jamendo.com/track/{TRACKS[maker]}"
    return {"kind": "music_withdrawn", "names": "track", "track": page}, lambda facts: facts.get("url") == page


# What was taken down, and which piece or recording that names.
TAKE_DOWNS = {
    "nothing": (None, lambda facts: False),
    "the page": ({"kind": "page_withdrawn", "date": DAY}, lambda facts: facts.get("date") == DAY),
    "the night": ({"kind": "music_withdrawn", "names": "night", "date": DAY}, lambda facts: facts.get("date") == DAY),
    "the night before": ({"kind": "music_withdrawn", "names": "night", "date": BEFORE}, lambda facts: facts.get("date") == BEFORE),
    "the maker in the files": of_maker(HELD),
    "the track in the files": of_track(HELD),
    "the maker of the result": of_maker(NEW),
    "the track of the result": of_track(NEW),
    "all of Jamendo": ({"kind": "all_jamendo_withdrawn"}, lambda facts: True),
    "a source": ({"kind": "music_withdrawn", "names": "source", "source": "Jamendo"}, lambda facts: True),
    "of a kind that nobody reads": ({"kind": "of_a_new_kind", "date": DAY}, None),
}
PAGE_STATES = ("no page", "a page with music")


def right_state(files, told, taken, page):
    """The rule, written a second time: the pair that must stand afterwards, the music of tonight, and the words of the line."""
    (pair, kind), (stored, says), (_, names) = FILES[files], RESULTS[told], TAKE_DOWNS[taken]
    if names is None:  # it may mean anything: what is there stays, and nothing is added
        return pair, None, {"take_down_without_a_name"}, False
    if any(names(part) for part in pair if isinstance(part, dict)):
        pair, kind = (NO_FILE, NO_FILE), "nothing"
    ours = kind == "ours" and pair
    of_page = page != "no page" and not any(map(names, music(PAGES_OWN))) and music(PAGES_OWN)
    of_result = says == "piece" and not any(map(names, music(NEW))) and music(NEW)
    tonight = ours or of_page or of_result or None
    if pair == tonight or kind == "nothing" and not tonight:
        return pair, tonight, set(), False
    if says != "not known" and (tonight or kind == "another"):
        return tonight or (NO_FILE, NO_FILE), tonight, set(), False
    return pair, tonight, {kind} - {"nothing", "another"}, kind in ("nothing", "another")


def held_files(root):
    def read(path):
        if not (root / path).exists():
            return NO_FILE
        text = (root / path).read_text(encoding="utf-8")
        return SPOILT if text == SPOILT else json.loads(text)
    return tuple(map(read, public_state.PIECE_FILES))


def put(root, pair):
    for path, part in zip(public_state.PIECE_FILES, pair):
        (root / path).unlink(missing_ok=True)
        if part is not NO_FILE:
            (root / path).write_text(part if part == SPOILT else json.dumps(part), encoding="utf-8")


@pytest.fixture(scope="module")
def editions(tmp_path_factory):
    """A folder with tonight's edition for each state of its page, and the store that goes with it."""
    made = {}
    for page in PAGE_STATES:
        store = InMemoryStateStore()
        seed(store, word=WORD)
        withdrawn.first_count(store)
        root = listening_root(tmp_path_factory.mktemp("edition"), store)
        if page != "no page":
            put(root, music(PAGES_OWN))
            assert sorted(handover.join(DAY, store, root)) == PAGE_FILES
        made[page] = root, store
    return made


class Cell:
    """One cell of the table: a folder and a store of its own."""

    def __init__(self, editions, base, files, told, page):
        first, store = editions[page]
        self.root, self.store = base / "public", InMemoryStateStore()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.copytree(first, self.root)
        self.store._run_records.update(json.loads(json.dumps(store._run_records)))
        put(self.root, FILES[files][0])
        if RESULTS[told][0]:
            self.store.save_run_record(f"soundtrack:{DAY}", RESULTS[told][0])

    def take_down(self, taken):
        entry = TAKE_DOWNS[taken][0]
        if entry and entry["kind"] in withdrawn.LISTED:
            withdrawn.take_down(self.store, "withdrawn:by-request-7", entry)
        elif entry:
            self.store.save_run_record("withdrawn:by-request-7", {**entry, "at": f"{DAY}T09:00:00+00:00"})

    def start(self, pages, arrives=True):
        pushes = []
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(public_state, "Branch", lambda *_: FolderBranch(self.root, pushes, None if arrives else [False] * 9))
            return public_state.make_right(self.root, self.store, music=True, pages=pages), pushes

    def page_music(self):
        path = self.root / PAGE
        return json.loads(path.read_text(encoding="utf-8"))["piece"] if path.exists() else "no page"


def wrong_in(cell, files, told, taken, page, pages):
    """What is not as the rule says after one start, after a start whose push was lost, and after a second one."""
    pair, tonight, trouble, left = right_state(files, told, taken, page)
    cell.start(pages, arrives=False)
    report, _ = cell.start(pages)
    if held_files(cell.root) != tuple(pair):
        yield f"the files hold {[part and part != SPOILT and part['url'] for part in held_files(cell.root)]}"
    if report.trouble - {"file_unreadable"} != trouble:
        yield f"trouble {report.trouble}"
    if (" left=" in report.line()) != left:
        yield report.line()
    shown = cell.page_music()
    if taken == "the page":
        wanted = "no page"
    elif taken == "of a kind that nobody reads" or not pages and page == "no page":
        wanted = "no page" if page == "no page" else music(PAGES_OWN)[0]
    elif not pages:
        wanted = None if any(map(TAKE_DOWNS[taken][1], music(PAGES_OWN))) else music(PAGES_OWN)[0]
    else:
        wanted = tonight and tonight[0]
    if shown != wanted:
        yield f"the page holds {shown and shown != 'no page' and shown['maker']}"
    _, pushes = cell.start(pages)
    if pushes:
        yield f"a second start pushed {pushes}"


TABLE = list(itertools.product(FILES, RESULTS, TAKE_DOWNS, PAGE_STATES, (False, True)))


@pytest.mark.parametrize("files", FILES)
def test_only_a_take_down_by_name_or_a_finished_result_changes_the_two_record_files(files, editions, tmp_path):
    wrong = [(*cell, what) for cell in TABLE if cell[0] == files
             for what in self_made(editions, tmp_path, *cell)]
    assert not wrong, f"{len(wrong)} of {len(TABLE) // len(FILES)}: " + "\n".join(map(str, wrong[:12]))


def self_made(editions, base, files, told, taken, page, pages):
    cell = Cell(editions, base, files, told, page)
    cell.take_down(taken)
    yield from wrong_in(cell, files, told, taken, page, pages)


@pytest.mark.parametrize("pages", [False, True])
@pytest.mark.parametrize("files", ["no files", "yesterday's"])
def test_a_take_down_after_the_music_went_out_wins_over_the_stored_result_at_every_later_start(files, pages, editions, tmp_path):
    """The other order. The tool takes the page's own files and the record files away itself, or dies before it."""
    for taken, tool_died in itertools.product(list(TAKE_DOWNS)[1:-1], (False, True)):
        cell = Cell(editions, tmp_path, files, "a piece", "no page")
        cell.start(pages)
        assert held_files(cell.root) == tuple(music(NEW))
        cell.take_down(taken)
        names = TAKE_DOWNS[taken][1]
        gone = any(map(names, music(NEW)))
        if gone and not tool_died:
            put(cell.root, (NO_FILE, NO_FILE))
        for _ in range(2):
            cell.start(pages)
            # A page that is taken down takes the two record files of its date along, whether the tool lived to do it or not.
            assert held_files(cell.root) == ((NO_FILE, NO_FILE) if gone else tuple(music(NEW))), (taken, tool_died)
            assert cell.page_music() in (("no page",) if taken == "the page" or not pages else (None,) if gone else (music(NEW)[0],)), taken


@pytest.mark.parametrize("told", [told for told, (_, says) in RESULTS.items() if says != "piece"])
def test_yesterday_s_record_files_beside_tonight_s_edition_are_never_tonight_s_music(told, editions, tmp_path):
    """Even when both nights have the same word: the date decides."""
    cell = Cell(editions, tmp_path, "yesterday's", told, "no page")
    assert load_piece(cell.root, BEFORE, WORD)["maker"] == OLD and load_piece(cell.root, DAY, WORD) is None
    assert handover.join(DAY, cell.store, cell.root) and cell.page_music() is None
    cell.start(True)
    assert cell.page_music() is None and load_piece(cell.root, DAY, WORD) is None
