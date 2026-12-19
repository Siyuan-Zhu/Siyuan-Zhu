"""One step that makes the public state of the nightly music right.

It reads the private list of take-downs and the stored results of the nights, works out what the public branch must hold,
compares that with what the branch holds now, and puts the difference there. Take-downs go first, all nights in one commit. What
made a wrong state does not matter: an earlier start that died, a push that was lost, a take-down that came late. Every start
ends in the same state, and a start with nothing to change makes no commit.

The commit is made beside the checkout, on top of the branch as it was just fetched, and is pushed without force. So a push
that fails leaves nothing to take back, and a commit or a change of somebody else in the checkout is neither sent nor lost.
It calls no model and pays for nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Any, Callable, Mapping

from src.sound import handover, withdrawn
from src.sound.handover import FOLDER
from src.zeitgeist.own_group import run_with_budget
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH, listen_night, load_json, public_json

EDITION_FILES = (handover.FEED_PATH, handover.MANIFEST_PATH, *(path for path, _ in handover.PLATES))
PIECE_FILES = (SOUNDTRACK_PATH, RECORDING_PATH)
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
IDENTITY = {"GIT_AUTHOR_NAME": "github-actions[bot]", "GIT_AUTHOR_EMAIL": BOT_EMAIL, "GIT_COMMITTER_NAME": "github-actions[bot]",
            "GIT_COMMITTER_EMAIL": BOT_EMAIL, "GIT_TERMINAL_PROMPT": "0"}
# The night's own record in the store. While its reason is "chosen" it holds the piece and the recording as they go public.
RESULT_KIND = "soundtrack"
ATTEMPTS = 3
# A start that would give music or a page to more nights than this is wrong about something, so it gives none.
MAX_ADDED = 3
GIT_SECONDS = 60.0
# The listening page of the newest night may take this much; then the piece goes out without it.
PAGE_SECONDS = 60.0
# The cleaning of the private records; what is left of it the next start does.
CLEAN_SECONDS = 60.0
STEP_SECONDS = 150.0
# The branch that the site is made from.
PUBLIC_BRANCH = "main"

NO_MUSIC = (None, None)
# The names that the take-down tool gives, and the only ones that may stand in a public log: a person may have written anything into one.
PLAIN_NAME = re.compile(r"withdrawn:([0-9]{4}-[0-9]{2}-[0-9]{2}(:[0-9]{1,3})?|all-jamendo)")

Edits = dict[str, "bytes | None"]  # a path to its new content, or to None when the file goes


class Trouble(Exception):
    """The public state could not be made right now. The code is a fixed word; what git or the store said goes no further."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Report:
    """What one start did, in fixed words and counts that may stand in a public log."""

    silenced: set[str] = field(default_factory=set)
    added: set[str] = field(default_factory=set)
    page: str = ""  # why the newest night has no new page
    left: str = ""  # why the two record files stay as they are though they are not tonight's
    current: bool = False  # the newest night is public as its result says
    trouble: set[str] = field(default_factory=set)
    unclear: int = 0
    stopped_by: set[str] = field(default_factory=set)  # the names of the entries that stop new music, until a person ends that
    cleaned: int = 0  # private documents that lost a name or were past their term

    def line(self) -> str:
        """main_clean says that the branch is right. It is not the word for a take-down that is done: the site is asked for that."""
        word = "trouble:" + ",".join(sorted(self.trouble)) if self.trouble else "main_clean"
        page = f" page={self.page}" if self.page else ""
        names = {name if PLAIN_NAME.fullmatch(name) else withdrawn.UNNAMED for name in self.stopped_by}
        stopped = f" stopped_by={','.join(sorted(names))}" if names else ""
        left = f" left={self.left}" if self.left else ""
        cleaned = f" cleaned={self.cleaned}" if self.cleaned else ""
        return f"music_public={word} silenced={len(self.silenced)} added={len(self.added)} unclear={self.unclear}{stopped}{page}{left}{cleaned}"


def _ours(path: str) -> bool:
    folder, _, name = path.rpartition("/")
    return path in PIECE_FILES or folder == FOLDER and listen_night(name) is not None


class Branch:
    """The public branch that the checkout follows, as it was last fetched, and the one way to change it."""

    def __init__(self, root: Path, run: Callable, left: Callable[[], float]) -> None:
        self.root, self.run, self.left = root, run, left
        self.remote = self.name = self.commit = ""
        self.blobs: dict[str, str] = {}
        self._read: dict[str, bytes] = {}

    def git(self, *args: str, code: str = "git", content: bytes | None = None, index: str | None = None) -> bytes:
        left = self.left()
        if left <= 0:
            raise Trouble("no_time")
        env = {**os.environ, **IDENTITY, **({"GIT_INDEX_FILE": index} if index else {})}
        try:
            done = self.run(["git", *args], cwd=str(self.root), env=env, input=content, capture_output=True, timeout=min(left, GIT_SECONDS))
        except (subprocess.SubprocessError, OSError):
            raise Trouble(code) from None
        if done.returncode != 0:
            raise Trouble(code)
        return done.stdout

    def fetch(self, *paths: str) -> None:
        """The newest commit of the branch, and which of these paths and of the job's own files it holds."""
        followed = self.git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").decode().strip()
        self.remote, _, self.name = followed.partition("/")
        self.git("fetch", "--quiet", "--no-tags", self.remote, f"refs/heads/{self.name}")
        self.commit = self.git("rev-parse", "FETCH_HEAD").decode().strip()
        listed = self.git("ls-tree", "-r", "-z", "--full-tree", self.commit, "--", FOLDER, *PIECE_FILES, *paths)
        entries = (item.split("\t", 1) for item in listed.decode("utf-8", "surrogateescape").split("\0") if item)
        self.blobs = {path: facts.split()[2] for facts, path in entries if facts.startswith("100")}

    def read(self, path: str) -> bytes | None:
        blob = self.blobs.get(path)
        if blob is not None and blob not in self._read:
            self._read[blob] = self.git("cat-file", "blob", blob)
        return None if blob is None else self._read[blob]

    def json(self, path: str) -> Any:
        """The object that a file holds: None when there is no such file, and an empty one when it cannot be read as an object."""
        raw = self.read(path)
        if raw is None:
            return None
        try:
            value = load_json(raw)
        except (ValueError, RecursionError):
            value = None
        return value if isinstance(value, dict) else {}

    def files(self, night: str) -> list[str]:
        return [path for path in self.blobs if path.startswith(f"{FOLDER}/{night}") and _ours(path)]

    def strays(self) -> set[str]:
        """The nights beside whose files lies one that no step makes: only a person can tell what it is."""
        names = (path[len(FOLDER) + 1:] for path in self.blobs if path.startswith(FOLDER + "/") and not _ours(path))
        return {night for name in names if (night := listen_night(name[:10] + ".json"))}

    def nights(self) -> list[str]:
        return sorted({night for path in self.blobs if path.startswith(FOLDER + "/") and (night := listen_night(path[len(FOLDER) + 1:]))})

    def push(self, edits: Mapping[str, bytes | None], message: str, last_look: Callable[[], None]) -> None:
        """One commit with exactly these edits on top of what was fetched, pushed without force. A branch that has moved refuses it.
        last_look is called directly before the push, and stops it by raising."""
        with tempfile.TemporaryDirectory() as scratch:
            index = str(Path(scratch) / "index")
            self.git("read-tree", self.commit, index=index)
            for path, content in sorted(edits.items()):
                if content is None:
                    self.git("update-index", "--force-remove", "--", path, index=index)
                else:
                    blob = self.git("hash-object", "-w", "--no-filters", "--stdin", content=content).decode().strip()
                    self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", index=index)
            tree = self.git("write-tree", index=index).decode().strip()
        changed = self.git("diff-tree", "-r", "-z", "--name-only", self.commit, tree).decode("utf-8", "surrogateescape").split("\0")
        if not all(_ours(path) for path in changed if path):
            raise Trouble("wrong_paths")
        made = self.git("commit-tree", tree, "-p", self.commit, "-m", message).decode().strip()
        last_look()
        self.git("push", "--quiet", self.remote, f"{made}:refs/heads/{self.name}", code="push_failed")


def _put_right(branch: Branch, plan: Callable[[], Edits], message: str, nights: set[str], *paths: str,
               last_look: Callable[[], None] = lambda: None) -> None:
    """Fetch, work out the difference, push it; again from the start when the push did not go through, because the branch may have
    moved, the last look may have stopped it, or the answer may have been lost. It ends only when a new fetch shows no difference.
    The plan notes the nights that it changes; when nothing went out they are none."""
    stop = Trouble("push_failed")
    for attempt in range(ATTEMPTS + 1):
        try:
            branch.fetch(*paths)
            edits = {path: content for path, content in plan().items() if branch.read(path) != content}
            if not edits:
                return
            if attempt < ATTEMPTS:
                branch.push(edits, message, last_look)
        except Trouble as fault:
            stop = fault
        except OSError:
            stop = Trouble("disk")
    nights.clear()
    raise stop


def _silence(branch: Branch, taken: withdrawn.TakeDowns, report: Report) -> Edits:
    """What the take-downs take away, on every night that is there, however old. Nothing goes that none of them names."""
    edits: Edits = {}
    unreadable = False
    for night in branch.nights():
        path = f"{FOLDER}/{night}.json"
        record = branch.json(path)
        if night in taken.pages or record == {} and night in taken.nights:
            edits.update(dict.fromkeys(branch.files(night)))
        elif record == {}:
            unreadable = True
        elif record and (record.get("piece") or record.get("recording")) and taken.name(night, record.get("piece"), record.get("recording")):
            edits[path] = public_json({**record, "piece": None, "recording": None})
        else:
            continue
        if path in edits:
            report.silenced.add(night)
    # The two record files go together when one of them is named, or has the date of a page that went: a spoilt one shields no other.
    for held in map(branch.json, PIECE_FILES):
        unreadable = unreadable or held == {}
        if held and (taken.name(held.get("date"), held, held) or str(held.get("date")) in taken.pages):
            edits.update({name: None for name in PIECE_FILES if name in branch.blobs})
            report.silenced.add(str(held.get("date")))
    if unreadable:
        report.trouble.add("file_unreadable")
    report.trouble |= {f"stray_file:{night}" for night in branch.strays()}
    return edits


def _results(store: Any) -> dict[str, tuple]:
    """What each finished night says: the piece and the recording that it stored, or nothing when it ended without music. A night
    that is still running, or that died, is not in it."""
    try:
        records = store.load_run_records(limit=withdrawn.WHOLE_LIST)
    except (Exception, SystemExit):
        raise Trouble("results_unread") from None
    if not any(record.get("kind") == withdrawn.COUNT_KIND for record in records):  # its name ends the list: without it the list is short
        raise Trouble("results_unread")
    finished = [record for record in records if record.get("kind") == RESULT_KIND and isinstance(record.get("date"), str)
                and isinstance(record.get("reason"), str) and record["reason"] not in ("", "started")]
    return {record["date"]: (record.get("piece"), record.get("recording")) if record["reason"] == "chosen" else () for record in reversed(finished)}


def _lay(folder: Path, files: Mapping[str, bytes | None]) -> None:
    for path, content in files.items():
        if content is not None:
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(content)


def _add(branch: Branch, store: Any, taken: withdrawn.TakeDowns, results: Mapping[str, tuple], pages: bool, report: Report) -> Edits:
    """What the newest night of the public feed must have, and the music that an older silent page never got. Facts are compared,
    not bytes: an older page is written only when it lacks its piece, the two record files only when they hold other music.

    Only a finished result of tonight changes the two record files here. What is missing, cannot be read, is not finished or does
    not fit is not known: the files stay, and the report says it."""
    late, report.page, report.left = report.page == "timeout", "", ""
    edits: Edits = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:  # a page part that was left behind may still write
        folder = Path(scratch)
        _lay(folder, {path: branch.read(path) for path in EDITION_FILES})
        feed = handover._feed(folder)
        if not feed:
            raise Trouble("no_feed")
        day = max(feed)
        word = handover.feed_values(feed[day])["word"]
        held = tuple(branch.json(path) for path in PIECE_FILES)
        told = results.get(day)
        # The record files first, because a person may have put a piece there; then the page; then the stored result.
        offers = [] if day in taken.pages else [held, handover.music_of_page(branch.json(f"{FOLDER}/{day}.json") or {}), told or NO_MUSIC]
        music = next((offer for offer in offers if handover.fits(day, word, *offer) and not taken.name(day, *offer)), NO_MUSIC)
        files = {path: part and public_json(part) for path, part in zip(PIECE_FILES, music)}
        known = told is not None and (not told or handover.fits(day, word, *told))
        a_pair = held == NO_MUSIC or all(held) and handover.fits(held[0].get("date"), held[0].get("word"), *held)
        if known and (music != NO_MUSIC or a_pair):
            if held != music:
                edits.update(files)
        elif not a_pair:
            report.trouble.add("not_a_pair" if all(held) else "half_a_piece")  # a person's, or a spoilt one: nothing goes for that
        elif held != music:
            report.left = "result_not_known"
        if pages:
            _lay(folder, {**files, **{path: branch.read(path) for path in branch.files(day)}})
            made: dict[str, Any] = {}
            # Asked once a start when it hangs: it would hang again.
            in_time = not late and run_with_budget(lambda: made.update(answer=handover.join(day, store, folder, taken)),
                                                   min(PAGE_SECONDS, branch.left()), name="page")
            answer = made.get("answer", "not_written") if in_time else "timeout"
            if isinstance(answer, list):
                edits.update({path: (folder / path).read_bytes() for path in answer})
            elif answer not in ("no_piece", "withdrawn"):  # no_piece: the page is current, and has no music
                report.page = answer
    for night in branch.nights() if pages else ():
        path = f"{FOLDER}/{night}.json"
        page, lost = branch.json(path), results.get(night) or NO_MUSIC
        if night == day or not page or page.get("piece") or not handover.fits(night, page.get("word"), *lost) or taken.name(night, *lost):
            continue
        record = {**page, "piece": lost[0], "recording": handover.page_sound(lost[1])}
        try:
            handover.check_record(record)
            edits[path] = public_json(handover.public_record(record))
        except (ValueError, KeyError, TypeError):
            report.trouble.add("file_unreadable")
    added = {listen_night(Path(path).name) for path, content in edits.items() if path.startswith(FOLDER) and branch.read(path) != content}
    if music[0] and any(path in PIECE_FILES for path in edits):
        added.add(day)
    if len(added) > MAX_ADDED:
        raise Trouble("too_many_additions")
    report.added |= added
    return edits


def make_right(root: Path | str, store: Any, *, music: bool = False, pages: bool = False,
               clean: Callable[[withdrawn.TakeDowns], int] | None = None, run: Callable = subprocess.run,
               clock: Callable[[], float] = time.monotonic, seconds: float = STEP_SECONDS) -> Report:
    """Make the public state right and say how it ended. Never raises. Take-downs are answered whatever is switched on; music adds
    what the stored results say, and pages their listening pages too. Last, and whatever became of the public branch, clean takes
    the same names out of the private records."""
    report, until = Report(), clock() + seconds
    branch = Branch(Path(root), run, lambda: until - clock())
    taken = None

    def look() -> withdrawn.TakeDowns:
        try:
            return withdrawn.checked(store)
        except withdrawn.Unsure as stop:
            raise Trouble(stop.reason) from None

    def take_down() -> None:
        nonlocal taken
        taken = look()
        report.unclear = taken.unclear
        report.stopped_by = taken.nameless | taken.unread
        if report.stopped_by:
            report.trouble.add("take_down_without_a_name")
        _put_right(branch, lambda: _silence(branch, taken, report), "Take the music out that was taken down", report.silenced)

    def plan() -> Edits:
        if taken.nameless or taken.unread:
            raise Trouble("take_down_without_a_name")
        return _add(branch, store, taken, results, pages, report)

    def the_same() -> None:
        nonlocal taken
        before, taken = taken, look()  # a take-down may come at any time; the next attempt plans with what was read here
        if taken != before:
            raise Trouble("take_downs_changed")

    try:
        take_down()
        # A take-down that cannot be understood may mean the very piece that would go out now.
        if music and not (taken.nameless or taken.unread):
            try:
                results = _results(store)
                _put_right(branch, plan, "Put the night's music in its place", report.added, *EDITION_FILES, last_look=the_same)
                report.current = True
            except Trouble as stop:
                report.trouble.add(stop.code)  # the music may have gone out all the same
            take_down()  # one that came meanwhile
    except Trouble as stop:
        report.trouble.add(stop.code)
    except Exception:
        report.trouble.add("error")
    if branch.name not in ("", PUBLIC_BRANCH):  # made right all the same, so that it can be tried; but nothing of it is public
        report.trouble.add("not_main")
    if clean and taken:
        done: dict[str, int] = {}
        if run_with_budget(lambda: done.update(cleaned=clean(taken)), CLEAN_SECONDS, name="clean") and done:
            report.cleaned = done["cleaned"]
        else:
            report.trouble.add("private_record")
    return report
