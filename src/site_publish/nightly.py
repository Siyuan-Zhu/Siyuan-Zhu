"""The night's page goes up by itself: canary first, then the front, with the way back.

Everything outside (clock, store, builder, host) comes through World, so the tests can stand in for each part.
The site that is up is always one kept folder, sealed: kept/DATE/site with kept/DATE/SEAL (kept_as). The log says which one is up.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from src.sound.edition import JAMENDO_HOST
from src.sound.listen_page import PRIVACY_LINES, _privacy_body, with_icon_of
from src.sound.space import arrangement_of

KEEP = 7
TAKEN = "taken"   # what the night's row says of a page that somebody chose and that was built
SAME_KIND = "not taken: like the page before, "   # and its kind (kinds.py)
LAST_TRY = dt.time(7, 13)
QUIET_FROM = dt.time(2, 30)          # from here until the edition is on main, nothing is uploaded
UP_RESULTS = ("green", "recovered", "rolled_back")
HOST_TOOL = ".hostinger"            # the host tool may leave this in a folder it was started in; never ours, never compared


class Red(Exception):
    """Stops the night; the text says why, in one line."""


@dataclass
class Built:
    folder: Path   # the sealed folder that would be the whole site tonight
    name: str      # PAGE or QUIET
    seal: str
    quiet: Path | None = None   # the same night without its piece, when it has one


class Unread(Red):
    """The list of take-downs, or a page's credit, could be read in part. nights: those whose piece is named for sure."""

    def __init__(self, why: str, nights: list[str]):
        super().__init__(why)
        self.nights = nights


class Unseen(Red):
    """No place that looks for us gets any answer from the site, so what is up is not known to be wrong."""


class Unsent(Red):
    """The upload failed before the host was asked to change the site."""


def served(paths) -> list[str]:
    """The paths a visitor can ask for: none with a part that starts with a dot (.htaccess, the host tool's .hostinger/)."""
    return [p for p in paths if not any(part.startswith(".") for part in p.split("/"))]


def files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and not p.relative_to(folder).as_posix().startswith(HOST_TOOL + "/")}


def seal(folder: Path) -> str:
    found = files(folder)
    stray = [p for p in found if any(part.startswith(".") for part in p.split("/")) and p != ".htaccess"]
    if stray:
        raise Red(f"a file that is not ours in the folder: {stray[0]}")
    return hashlib.sha256("".join(f"{hashlib.sha256(found[p]).hexdigest()}  {p}\n" for p in sorted(found)).encode()).hexdigest()


def gone(old: Path, new: Path) -> list[str]:
    """The paths a visitor could ask for in old that new does not have: after new goes up, none may answer with old's bytes."""
    return sorted(set(served(files(old))) - set(files(new)))


NIGHT_PAGE = re.compile(r"(\d{4}-\d{2}-\d{2})/index\.html")
# One piece in LICENCES.txt as the builder writes it (src/sound/listen_page.py, _licences): the night and the title, the credit, the track's page.
CREDIT = re.compile(r"^(\d{4}-\d{2}-\d{2})  \S.*\n  \S.*\n  \S.*\n", re.M)
CREDITS = "Music on this site\n\n"


def playing(folder: Path) -> set[str]:
    """The nights of a site whose page has a player."""
    return {match[1] for path, data in files(folder).items() if (match := NIGHT_PAGE.fullmatch(path)) and b"<audio" in data}


def uncredited(folder: Path) -> list[str]:
    """The nights with a player that the site's list of credits does not name: a site that was put up before the list spoke for all nights."""
    nights = playing(folder)
    if not nights:
        return []
    return sorted(nights - {match[1] for match in CREDIT.finditer((folder / "LICENCES.txt").read_text("utf-8"))})


def with_credits(text: str, credits: dict[str, str]) -> str:
    """The site's list of credits with these pieces, newest night first, and the rest of it as it is."""
    rest = CREDIT.sub("", text.removeprefix(CREDITS)).lstrip("\n")
    return (CREDITS + "\n".join(credits[night] for night in sorted(credits, reverse=True)) + "\n" if credits else "") + rest


def for_all_nights(into: Path, other: Path) -> None:
    """The builder makes one night, so its rules, list of credits and privacy page speak for that night alone. On a site with other nights they
    must let every player load its sound, credit every piece and name the music's host. into has one side's three files, other the other side's."""
    nights = playing(into)
    if not nights:
        return
    rules = into / ".htaccess"
    rules.write_text(rules.read_text("utf-8").replace("media-src 'none'", f"media-src https://{JAMENDO_HOST}"), "utf-8")
    listed, others = ((side / "LICENCES.txt").read_text("utf-8") for side in (into, other))
    credits = {match[1]: match[0] for text in (others, listed) for match in CREDIT.finditer(text) if match[1] in nights}
    if credits:
        (into / "LICENCES.txt").write_text(with_credits(listed, credits), "utf-8")
    quiet, music = (_privacy_body(PRIVACY_LINES[plays]) for plays in (False, True))
    for side in (into, other):   # tonight's page is always in the builder's present words; an older one may not be
        page = (side / "privacy/index.html").read_text("utf-8").replace(quiet, music)
        if "Jamendo" in page:
            (into / "privacy/index.html").write_text(page, "utf-8")
            return
    raise Red("a night has music and no privacy page names its host")


def same_icon(site: Path) -> None:
    """The privacy page shows the icon of the front page, whichever night that is now: an icon lies in its night's folder and goes with it."""
    page, front = site / "privacy/index.html", site / "index.html"
    if page.exists() and front.exists():
        page.write_text(with_icon_of(page.read_text("utf-8"), front.read_text("utf-8")), "utf-8")


SIZE_WATCH = 500_000_000   # the site grows by one night a day; past this the night's row says so


def front_night(site: Path) -> str | None:
    """The night that the front page shows."""
    front = (site / "index.html").read_bytes()
    return next((page.parent.name for page in site.glob("*-*-*/index.html") if page.read_bytes() == front), None)


def carried(front: Path, last: Path, day: str, into: Path) -> None:
    """Tonight's front with every night and marked file of the site that is up (last): no past /DATE/ page is dropped. Tonight's own
    night is the builder's; a marked file with one name and two contents is refused."""
    keep_copy(front, into)
    mine, old = files(front), files(last)
    for path, data in old.items():
        top = path.split("/", 1)[0]
        is_night = len(top) == 10 and top[4] == "-" and top != day and "/" in path
        if not (is_night or path.startswith("a/")):
            continue
        if path in mine:
            if mine[path] != data and path.startswith("a/"):
                raise Red(f"a marked file has one name and two contents: {path}")
            continue
        (into / path).parent.mkdir(parents=True, exist_ok=True)
        (into / path).write_bytes(data)
    for_all_nights(into, last)
    same_icon(into)


def keep_copy(source: Path, into: Path) -> None:
    shutil.copytree(source, into, ignore=lambda d, names: [n for n in names if n == HOST_TOOL])


def union(last: Path, tonight: Path, day: str, into: Path) -> list[str]:
    """Last night's site with tonight's night folder and its marked files beside it. Returns the paths that are tonight's."""
    if into.exists():
        raise Red("the canary folder is there already")
    keep_copy(last, into)
    old, new, added = files(last), files(tonight), []
    if day + "/index.html" not in new:
        raise Red("tonight's folder has no page of its night")
    if "index.html" not in old:   # every older night was taken down
        shutil.copyfile(tonight / day / "index.html", into / "index.html")
    for path, data in new.items():
        if not (path.startswith(day + "/") or path.startswith("a/")):
            continue
        if path in old:
            if old[path] != data:
                raise Red(f"tonight's file has last night's name with other bytes: {path}")
            continue
        (into / path).parent.mkdir(parents=True, exist_ok=True)
        (into / path).write_bytes(data)
        added.append(path)
    for_all_nights(into, tonight)
    same_icon(into)
    return [p for p in new if p.startswith(day + "/")] + [p for p in added if p.startswith("a/")]


ON_WRITE = None   # called after each log line, so a runner can copy the kept nights and the log somewhere lasting at once


class Log:
    def __init__(self, kept: Path):
        self.path, self.broken, self.push_failed = kept / "LOG.jsonl", 0, False

    def rows(self) -> list[dict]:
        """Every whole line; a broken one (a cut write) is skipped and counted in self.broken."""
        self.broken, rows = 0, []
        for line in (self.path.read_text().splitlines() if self.path.exists() else []):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                self.broken += 1
        return rows

    def of(self, day: str) -> list[dict]:
        return [row for row in self.rows() if row.get("day") == day]

    def up(self) -> str | None:
        """The kept night that the last checked upload put up."""
        ups = [row["up"] for row in self.rows() if row.get("result") in UP_RESULTS and row.get("up")]
        return ups[-1] if ups else None

    def seen_before(self, day: str, away) -> tuple[str | None, str | None]:
        """The night whose page a visitor saw last beside this night's own, and the kind of that page. away: the nights that were taken down."""
        night, kinds = None, {}
        for row in self.rows():
            if row.get("result") not in UP_RESULTS or not row.get("up") or row["up"] == day or row["up"] in away:
                continue
            night = row["up"]
            if row.get("day") == night and row.get("kind"):   # else the kind is that of a page that was taken back
                kinds[night] = row["kind"]
        return night, kinds.get(night)

    def write(self, row: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as out:
            out.write(json.dumps(row, sort_keys=True, default=str) + "\n")
        self.push_failed = False
        if ON_WRITE is not None:
            try:
                ON_WRITE(self.path.parent)
            except Exception:
                self.push_failed = True   # the line is kept here; the runner copies everything again at the end and says if it cannot


@contextmanager
def alone(kept: Path):
    """One run at a time: the job, a rehearsal and a rollback never overlap."""
    kept.mkdir(parents=True, exist_ok=True)
    with open(kept / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Red("another run holds the lock") from None
        yield


def kept_nights(kept: Path) -> list[Path]:
    return sorted(p for p in kept.iterdir() if p.is_dir() and len(p.name) == 10 and p.name[4] == "-") if kept.exists() else []


def kept_as(night: Path) -> tuple[str, Path, Path]:
    """A kept night's seal, its site and its list of loose paths. The first copy of a night is in site/. A later one, with something taken out, goes
    beside it in a folder with its seal's name, and the SEAL file, written last, says which one counts: a copy to the bucket that breaks off
    halfway leaves a whole night there, the earlier or the later one."""
    mark = (night / "SEAL").read_text().strip() if (night / "SEAL").exists() else ""
    later = night / f"site-{mark[:12]}"
    return mark, later if mark and later.is_dir() else night / "site", night / f"LOOSE-{mark[:12]}.json"


def keep(kept: Path, day: str, folder: Path, loose=()) -> Path:
    """A site into kept/day with its seal. loose: the paths in which the host may still differ from it."""
    night, fresh = kept / day, kept / f".{day}-new"
    shutil.rmtree(fresh, ignore_errors=True)
    fresh.mkdir(parents=True)
    keep_copy(folder, fresh / "site")
    mark = seal(fresh / "site")
    (fresh / "SEAL").write_text(mark)
    if loose:
        (fresh / f"LOOSE-{mark[:12]}.json").write_text(json.dumps(sorted(loose)))
    if not night.exists():
        os.replace(fresh, night)
        return night / "site"
    old = [path for path in night.iterdir() if path.name != "SEAL"]
    site = night / f"site-{mark[:12]}"
    if site in old:   # the same site again: what is there may have been changed since
        shutil.rmtree(site)
    os.replace(fresh / "site", site)
    for name in [path.name for path in fresh.glob("LOOSE-*")] + ["SEAL"]:
        os.replace(fresh / name, night / name)
    for path in old:
        if path != site and path.name != f"LOOSE-{mark[:12]}.json":
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    shutil.rmtree(fresh)
    return site


def sealed(night: Path) -> Path:
    """A kept night's site, only when it is still as it was sealed."""
    mark, site, _ = kept_as(night)
    if not mark or not site.is_dir() or seal(site) != mark:
        raise Red(f"the kept night {night.name} is not as it was sealed")
    return site


def keep_quiet(kept: Path, day: str, built: Built) -> None:
    """The files that tonight's page without its piece has of its own, kept for the day that a take-down names the piece."""
    if built.quiet is None:
        return
    with_piece = files(built.folder)
    with tempfile.TemporaryDirectory(prefix="quiet-") as made:
        for path, data in files(built.quiet).items():
            if (path.startswith((day + "/", "a/"))) and with_piece.get(path) != data:
                (Path(made) / path).parent.mkdir(parents=True, exist_ok=True)
                (Path(made) / path).write_bytes(data)
        keep(kept / "quiet", day, Path(made))


def cleared(kept: Path, site: Path, into: Path, away, withdrawn) -> tuple[Path, list[str]]:
    """A kept site without the nights taken down (away), and with the page without music for each night whose piece was taken down (withdrawn)
    and that has one kept. Returns the site itself when there is nothing to do, else the new folder, and the nights that it changed. With no
    night left it has no front page."""
    quiet = {}
    for night in set(withdrawn) - set(away):
        try:
            quiet[night] = files(sealed(kept / "quiet" / night))
        except Red:
            continue   # none kept, or not as it was kept: the caller finds the piece still there and says so
    changed = sorted({night for night in away if (site / night).is_dir()} | set(quiet))
    if not changed:
        return site, []
    front = front_night(site)
    keep_copy(site, into)
    for night in changed:
        if night not in quiet:
            shutil.rmtree(into / night)
            continue
        for path, data in quiet[night].items():
            (into / path).parent.mkdir(parents=True, exist_ok=True)
            (into / path).write_bytes(data)
    if front in changed:   # a night without its piece stays the front page; for one that is away the newest night left takes its place
        left = [front] if front in quiet else sorted(page.parent.name for page in into.glob("*-*-*/index.html"))[-1:]
        (into / "index.html").unlink()
        for night in left:
            shutil.copyfile(into / night / "index.html", into / "index.html")
        same_icon(into)
    if (listed := into / "LICENCES.txt").exists():
        text = listed.read_text("utf-8")
        listed.write_text(with_credits(text, {match[1]: match[0] for match in CREDIT.finditer(text) if match[1] not in changed}), "utf-8")
    return into, changed


def loose(night: Path) -> set[str]:
    """The paths in which the host may still differ from a kept night, because the kept copy was cleared and the host maybe not yet."""
    paths = kept_as(night)[2]
    return set(json.loads(paths.read_text())) if paths.exists() else set()


def clear(world, kept: Path, name: str) -> list[str]:
    """Take out of a kept night what was taken down since, before anything is made from it: so neither the next site nor a way back can bring it
    up again, also when the list cannot be read later. Returns the nights that changed. Red when the list cannot be read now."""
    site, away = sealed(kept / name), world.away()
    try:
        withdrawn = world.taken_down(site)
    except Red as unread:
        withdrawn = getattr(unread, "nights", [])   # those that are named for sure; the night's last check reads the list again and says so
    with tempfile.TemporaryDirectory(prefix="clear-") as made:
        clean, changed = cleared(kept, site, Path(made) / "site", away, withdrawn)
        if changed:
            old, new = files(site), files(clean)
            keep(kept, name, clean, loose(kept / name) | {path for path in old.keys() | new.keys() if old.get(path) != new.get(path)})
    return changed


def left_out(world, site: Path, night: str) -> str | None:
    """Why the piece of this night may not go up: a take-down names it, or the list has something in it that nobody can read. None when it may."""
    try:
        named = night in world.taken_down(site)
    except Red as unread:
        if night not in getattr(unread, "nights", []):
            return "left out: nobody can say whether it was taken down"
        named = True
    return "left out: taken down" if named else None


def is_up(world, night: Path, absent=()) -> bool:
    """Whether the host has this kept night, apart from what was cleared in it."""
    site = sealed(night)
    return world.live_equals(site, [path for path in files(site) if path not in loose(night)], absent=absent, rounds=1)


def prune(kept: Path, up: str | None) -> list[str]:
    nights, gone = kept_nights(kept), []
    for old in [p for p in nights if p.name != up]:
        if len(nights) - len(gone) <= KEEP:
            break
        shutil.rmtree(old)
        gone.append(old.name)
    return gone


def may_upload(world) -> None:
    now = world.now()
    if now.time() >= QUIET_FROM and not world.edition_ready(now.date().isoformat()):
        raise Red("between 02:30 and the edition nothing is uploaded")


def start(log: Log, row: dict) -> None:
    """The line that an upload starts, saved before the upload: without it a killed run could not be found and put back."""
    log.write({**row, "result": "uploading"})
    if log.push_failed:
        log.write({**row, "result": "red", "uploaded": False, "why": "the start could not be saved"})   # so the next try is not held back
        raise Red("the start of the upload could not be saved: nothing uploaded")


def since_the_last_rollback(log: Log, day: str) -> list[dict]:
    """The rows of this day after the last rollback of any night: a rollback ends checked, so what was open before it is settled."""
    rows = log.rows()
    ends = [n for n, r in enumerate(rows) if r.get("result") == "rolled_back"]
    return [r for r in rows[ends[-1] + 1 if ends else 0:] if r.get("day") == day]


def taken_back(log: Log, day: str) -> bool:
    """A person's rollback put another night up after an upload of this day, whatever became of that upload. rollback writes its own name as the
    row's first step; the rollback that settled makes by itself doesn't."""
    sent = False
    for r in log.rows():
        if sent and r.get("result") in ("rolled_back", "unseen") and "rollback" in r.get("steps", []) and r.get("day") != day:
            return True
        sent = sent or r.get("day") == day and r.get("result") == "uploading"
    return False


def unfinished(rows: list[dict]) -> bool:
    """An upload started and not ended green or back up: a red after an upload, or an 'uploading' line with no end after it. One that nobody could
    check is ended: the next run settles it first. A red that says
    that nothing was uploaded ends a start: no try gets that far while an earlier one is open. What came before a "still_up" line is settled."""
    started, looked = False, [n for n, r in enumerate(rows) if r.get("result") == "still_up"]
    for r in rows[looked[-1] + 1 if looked else 0:]:
        if r.get("result") == "uploading":
            started = True
        elif r.get("result") in (*UP_RESULTS, "unseen") or r.get("result") == "red" and r.get("uploaded") is False:
            started = False
        elif r.get("result") == "red" and (r.get("uploaded") or started):
            return True
    return started


def alert(alerts: Path, day: str, line: str) -> None:
    alerts.mkdir(parents=True, exist_ok=True)
    with (alerts / f"ALERT-{day}.txt").open("a") as out:
        out.write(line + "\n")


def first(world, kept: Path) -> dict:
    """The first kept night: the site that is up, read from the host and checked against it. Nothing is uploaded. It also counts the list of
    take-downs when nobody did, because no page is made while the list is not counted."""
    with alone(kept):
        counted = world.first_count()
        if kept_nights(kept):
            raise Red("there is a kept night already")
        copy = kept / ".first"
        shutil.rmtree(copy, ignore_errors=True)
        copy.mkdir(parents=True)
        there, missing = world.first_copy(copy)
        up = there[-1]
        if not world.live_equals(copy, None, rounds=1):
            raise Red("the copy is not what the host serves")
        keep(kept, up, copy)
        shutil.rmtree(copy)
        row = {"day": up, "at": world.now().isoformat(timespec="seconds"), "steps": ["first_copy"], "result": "green", "up": up, "uploaded": False,
               "take_downs": counted, "nights": there, "not_on_the_site": missing}
        Log(kept).write(row)
        return row


def night(world, kept: Path, day: str, alerts: Path, *, upload: bool = True, again: bool = False, by_hand: bool = False, last_try: dt.time = LAST_TRY) -> dict:
    """One try for the night of day. Returns the log row (also written). upload=False stops after the walk (rehearsal). again makes the night that is
    up anew, for a repair of the page: the way back is the one that was up. Only when nobody could check the new one (unseen) is it kept in its place:
    the site is whole either way, and the next start puts the new one right, never the old one. by_hand: a person started it. Only then does a night
    go up again that was up and was taken back since: the edition's own late start must not undo what a person did."""
    try:
        with alone(kept):
            return _night(world, kept, day, alerts, upload, again, by_hand, last_try)
    except Red as held:
        if "lock" not in str(held):
            raise
        row = {"day": day, "at": world.now().isoformat(timespec="seconds"), "steps": [], "result": "red", "why": str(held)}
        Log(kept).write(row)
        alert(alerts, day, f"{row['at']} nightly page: {held}")
        return row


def last_arrangement(kept: Path, day: str, up: str | None) -> str | None:
    """Where the page before this night had its words: the night that is up, else the newest kept one before it. None when that cannot be said."""
    try:
        before = kept / up if up and up < day else [night for night in kept_nights(kept) if night.name < day][-1]
        return arrangement_of((sealed(before) / before.name / "index.html").read_text("utf-8"))
    except (IndexError, OSError, ValueError, Red):
        return None


def made(world, day: str, half, work: Path) -> Built:
    """Tonight's page, built and walked: with its piece when it has one that may go out, else without music. Whatever fails with the
    piece, the chosen page too, is made again without it."""
    if piece := world.piece(day, work / "music"):
        try:
            built = walked(world, day, half, work / "out", piece)
            if not world.choice or world.choice == TAKEN or world.choice.startswith(SAME_KIND):   # nor is the piece at fault when its kind was
                return built
            world.music = f"left out: the chosen page with it was {world.choice}"
        except Exception as fault:
            world.music = "left out: " + (str(fault) if isinstance(fault, Red) else type(fault).__name__)
        world.keep_choice()   # the piece may have been the fault: without it the chosen page gets its try
    return walked(world, day, half, work / "out-quiet", [])


def walked(world, day: str, half, out: Path, piece: list) -> Built:
    """One page that passed its walk; Red on any fault. When another page than the usual one does not pass, whether it was chosen or taken to avoid a
    repeat, the usual one takes its place and keeps the piece."""
    built = world.build(day, half, out, piece)
    try:
        world.walk(built)
    except Exception:
        if not world.drop_choice():
            raise
        built = world.build(day, half, out.with_name(out.name + "-usual"), piece)
        world.walk(built)
    return built


def tell(row: dict, world) -> None:
    """Into the night's row: what the world says of the page that it built last."""
    for said in ("choice", "kind", "repeat", "turn", "composed", "fallback", "icon", "music"):
        row.pop(said, None)
        if getattr(world, said, None):
            row[said] = getattr(world, said)


def night_up(log: Log, kept: Path, day: str) -> str | None:
    """The night that is up: the one that the log names, else the newest kept one before this night."""
    return log.up() or ([night.name for night in kept_nights(kept) if night.name < day] or [None])[-1]


def still_there(world, night: Path) -> list[str] | str | None:
    """The nights on the site that were taken down, or whose piece was: also those that are out of its kept copy and maybe still on the host. The
    reason, when nobody can say."""
    try:
        site, waiting = sealed(night), {page[1] for path in loose(night) if (page := NIGHT_PAGE.fullmatch(path))}
        return sorted({*world.taken_down(site), *(day for day in world.away() if (site / day).is_dir()), *waiting}) or None
    except Red as unread:
        return str(unread)


def _night(world, kept, day, alerts, upload, again, by_hand, last_try):
    log, now, steps = Log(kept), world.now(), []
    row = {"day": day, "at": now.isoformat(timespec="seconds"), "steps": steps}
    earlier = log.of(day)
    if again:
        row["again"] = True
    if log.broken:
        row["log_broken"] = log.broken   # a cut line in the log (a crash mid-write) was skipped; the night's record says so
    if upload and not again and any(r.get("result") in ("green", "recovered") for r in (since_the_last_rollback(log, day) if by_hand else earlier)):
        return {**row, "result": "already_done"}
    if upload and not again and not by_hand and taken_back(log, day):
        return {**row, "result": "blocked", "why": "a person put another night back up after this one was sent: only a person sends it again"}
    if upload and unfinished(tries := since_the_last_rollback(log, day)):
        up, took_back = night_up(log, kept, day), any(step[0] == "way_back" and step[2] for r in tries for step in r.get("steps", []) if isinstance(step, list))
        if up is None or took_back or not still_whole(world, kept / up, [day + "/index.html"]):   # a page that was up and wrong is not sent again unseen
            return {**row, "result": "blocked", "why": "an upload this morning did not end green: a person looks first"}
        log.write({**row, "result": "still_up", "why": f"an upload did not end green, and {up} is still up whole"})
        steps.append(("still_up", up))
    work = kept / (f".{day}" + ("" if upload else "-rehearsal"))
    last_up, uploaded, sent = None, False, None
    try:
        if not world.edition_ready(day):
            if now.time() < last_try:
                row["result"] = "waiting"
                log.write(row)
                return row
            raise Red("no edition on main by 07:13")
        steps.append("edition")
        if again and not (upload and log.up() == day and (kept / day).is_dir()):
            raise Red("only the night that is up can be made again")
        if upload and not again:   # a rehearsal seals nothing, and a night that is up has its seal
            try:
                row["seal"] = world.seal(day)          # the holdout's seal comes before anything reads the night, and never stops the page
            except Exception as fault:
                row["seal"] = f"failed {type(fault).__name__}"
        if upload:
            if day in world.away():                        # Red when the list of take-downs cannot be read
                raise Red("this night was taken down")
            canary_only = (unchecked(log) or {}).get("front") is False and world.front_switch()
            if (left := settled(world, kept, alerts)) is not None:
                row["settled"] = left
                if log.up() == day and not canary_only:
                    return {**row, "result": "recovered", "up": day}
            if not again and not canary_only and (kept / day).is_dir() and world.live_equals(sealed(kept / day), None):
                row |= {"result": "recovered", "up": day}       # an earlier run put it up and stopped before its log line
                log.write(row)
                return row
            if not world.signed_in():
                raise Red("the host tool is not signed in")
        away = world.away()                             # Red when the list of take-downs cannot be read
        if day in away:
            raise Red("this night was taken down")
        address = world.photo_address(day)
        if not address:
            world.store_photo_address(day)              # also for a rehearsal: Red while its own switch is off
            address = world.photo_address(day)
            if not address:
                raise Red("no address of the night's photograph")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        half = world.make_half(day, address, work / "half.json")   # Red unless both plates equal main's
        steps.append("half")
        world.before, world.seen_before = last_arrangement(kept, day, log.up()), log.seen_before(day, away)
        built = made(world, day, half, work)
        tell(row, world)
        steps += [("built", built.name, built.seal), "walk"]
        if upload:
            try:
                keep_quiet(kept, day, built)
            except Exception as fault:
                row["quiet_copy"] = f"failed {type(fault).__name__}"   # the page goes up all the same
        if not upload:
            if not world.signed_in():   # else a mistyped token shows only at the first upload
                raise Red("the page is built and walked, but the host tool is not signed in")
            row["result"] = "walked"
            log.write(row)
            return row
        up = night_up(log, kept, day)
        if up is None or not (kept / up).is_dir():
            raise Red("no kept folder of the night that is up: the job cannot know what is up")
        if changed := clear(world, kept, up):
            row["cleared"] = changed
        if day in world.away():                         # the list again: the build takes minutes
            raise Red("this night was taken down")
        if built.quiet is not None and (why := left_out(world, built.folder, day)):   # tonight's own piece, taken down since the build began
            world.music = row["music"] = why
            built = world.build(day, half, work / "out-late", [])
            world.walk(built)
            tell(row, world)
        last_up, cut = sealed(kept / up), loose(kept / up)
        if not is_up(world, kept / up, sorted(set(gone(built.folder, last_up)) - cut)):   # nor when a part of tonight's page is up already
            raise Red(f"what is up is not the kept night {up}: nothing uploaded")
        if row.get("choice") != TAKEN:   # the page that is up stays, and a run after the choice is on main puts this night up
            row |= {"result": "held", "why": f"the chosen page was {row['choice']}" if "choice" in row else "nobody chose this night's page"}
            if left := still_there(world, kept / up):
                row["taken_down"] = left
            log.write(row)
            return row
        if not (last_up / "index.html").exists() and not world.front_switch():
            raise Red("every older night was taken down, so tonight's page has to be the front page: SITE_FRONT is off")
        steps.append(("up_is_known", up))
        if world.checked_from != "GitHub":
            raise Red("this machine gets no answer from the host: nothing uploaded, and a new run gets another machine")
        may_upload(world)
        canary = work / "canary"
        older = cleared(kept, last_up, work / "older", {day}, ())[0] if again else last_up
        tonight = union(older, built.folder, day, canary)
        if again and front_night(last_up) == day:   # the front page stays this night's
            shutil.copyfile(built.folder / day / "index.html", canary / "index.html")
        canary_seal = seal(canary)
        if canary_seal == seal(last_up) and not cut and not world.front_switch():
            row |= {"result": "green", "up": up, "uploaded": False, "why": "nothing new: what is up already holds tonight's page"}
            log.write(row)
            return row
        alert(alerts, day, f"{row['at']} nightly page: uploading; if no later line says green or back up, a person looks")
        start(log, row)
        uploaded, sent = True, canary
        world.upload(canary)
        if not world.live_equals(canary, None, absent=sorted(set(gone(last_up, canary)) | cut - files(canary).keys())):
            raise Red("the canary is not on the host as made")
        steps.append(("canary", canary_seal, len(tonight)))
        if world.front_switch():
            may_upload(world)
            world.verify(built)                                     # the builder's own seal, right before the upload
            front = work / "front"
            carried(built.folder, last_up, day, front)
            front_built = Built(front, built.name, built.seal)
            sent = front
            world.upload(front)
            asked = world.check_front(built, front)
            if asked is False or not world.live_equals(front, None, absent=gone(canary, front)):
                raise Red("the front is not on the host as sealed")
            if asked is None and world.checked_from == "GitHub":       # GitHub sees the site again
                asked = world.check_front(built, front)
                if asked is None:                                      # the files are right, and the host refuses the check of its rules
                    raise Unseen("GitHub gets no answer from the site")
                if not asked:
                    raise Red("the front is not on the host as sealed")
            if asked is None:
                row["rules"] = "not checked"                           # the second place compares files only
            steps.append("front")
            kept_site = keep(kept, day, front)
        else:
            steps.append("front_off")
            kept_site = keep(kept, day, canary)
        sizes = [p.stat().st_size for p in kept_site.rglob("*") if p.is_file()]
        row |= {"site_files": len(sizes), "site_bytes": sum(sizes)}
        if missing := uncredited(kept_site):
            row["uncredited"] = missing
        if left := still_there(world, kept / day):
            row["taken_down"] = left
        if sum(sizes) > SIZE_WATCH:
            row["size_watch"] = f"the site is {sum(sizes) // 1_000_000} MB"
        row |= {"result": "green", "up": day, "uploaded": True, "checked_from": world.checked_from}
        log.write(row)
    except Unseen as blind:
        if not uploaded:
            return _stopped(world, log, alerts, day, row, steps, blind, False, None, None, None, None)
        keep(kept, day, sent)
        row |= {"result": "unseen", "was_up": up, "front": sent.name == "front", "uploaded": True, "why": f"{blind}, so tonight's page could not be checked. It is probably up. Nothing more is uploaded, and it is checked before the next page goes up"}
        alert(alerts, day, f"{row['at']} nightly page: {row['why']}")
        log.write(row)
        return row
    except Exception as stop:
        return _stopped(world, log, alerts, day, row, steps, stop, uploaded, last_up, up if last_up is not None else None,
                        replaced=locals().get("canary") if uploaded else None, front=locals().get("front_built"))
    try:   # tidying after green never undoes the night
        (alerts / f"ALERT-{day}.txt").unlink(missing_ok=True)
        row["gone"] = prune(kept, day)
        shutil.rmtree(work, ignore_errors=True)
    except Exception as tidy:
        row["tidy"] = f"failed {type(tidy).__name__}"
    return row


def unchecked(log: Log) -> dict | None:
    """The row of the last upload when nobody could check it: day is the kept night that was sent, was_up the one before it."""
    ends = [r for r in log.rows() if r.get("result") in (*UP_RESULTS, "unseen") or r.get("result") == "red" and r.get("uploaded")]
    return ends[-1] if ends and ends[-1]["result"] == "unseen" else None


def settled(world, kept: Path, alerts: Path) -> str | None:
    """An upload that nobody could check, looked at again: it is up as made, or the night before it goes back up. Says which; None when none is
    open. Unseen while there is still no answer, Red when neither is up."""
    log = Log(kept)
    left = unchecked(log)
    if left is None:
        return None
    day, up = left["day"], left["was_up"]
    site, row = sealed(kept / day), {"day": day, "at": world.now().isoformat(timespec="seconds"), "steps": ["looked again"]}
    if world.live_equals(site, None, absent=gone(sealed(kept / up), site)):
        log.write({**row, "result": "recovered", "up": day, **({"kind": left["kind"]} if left.get("kind") else {})})
        (alerts / f"ALERT-{day}.txt").unlink(missing_ok=True)
        return f"{day} is up as made"
    may_upload(world)
    clear(world, kept, up)
    start(log, row)
    try:
        ok, fault = back_up(world, kept / up, [site]), None
    except Unseen as blind:
        log.write({**row, "day": up, "was_up": up, "result": "unseen", "uploaded": True, "why": f"{blind}: {up} was uploaded again and could not be checked"})
        raise
    except Exception as stop:
        ok, fault = False, stop
    finally:
        if day != up and not left.get("rollback"):
            shutil.rmtree(kept / day, ignore_errors=True)   # it was never right
    if not ok:
        log.write({**row, "result": "red", "uploaded": True, "why": "SITE MAY BE BROKEN"})
        raise Red(f"{day} is not up as made, and {up} did not go back up: SITE MAY BE BROKEN") from fault
    log.write({**row, "result": "rolled_back", "up": up})
    return f"{day} was not up as made: {up} is back up"


def back_up(world, night: Path, replaced: list[Path], also=frozenset()) -> bool:
    """A kept night up again, checked: all its files as kept, and none left of the replaced folders' own files, of what was cleared in it, or of
    these other paths (also). What was taken down is out of the kept night already (clear). Without a front page nothing goes up."""
    site = sealed(night)
    if not (site / "index.html").exists():
        return False
    world.upload(site)
    absent = {path for folder in replaced if folder is not None and folder.exists() for path in gone(folder, site)}
    up = world.live_equals(site, None, absent=sorted(absent | (loose(night) | also) - files(site).keys()))
    if up:
        kept_as(night)[2].unlink(missing_ok=True)   # the host is proven equal in every file
    return up


def still_whole(world, night: Path, others) -> bool:
    """Whether the host has every file of a kept night and answers none of these other paths. False when that cannot be said."""
    try:
        site = sealed(night)
        return world.live_equals(site, None, absent=sorted((loose(night) | set(others)) - files(site).keys()))
    except Exception:
        return False


def way_back(world, night: Path, replaced: list[Path], also=frozenset()) -> tuple[bool, str]:
    """back_up in place of an upload that failed, and the words for the alert and the row."""
    why = ""
    try:
        ok = back_up(world, night, replaced, also)
    except Unseen:
        return False, "last night was uploaded again and could not be checked"
    except Exception as fault:
        ok, why = False, f" ({fault})" if isinstance(fault, Red) else ""
    return ok, "last night is back up" if ok else f"SITE MAY BE BROKEN: last night did not go back up{why}"


def _stopped(world, log, alerts, day, row, steps, stop, uploaded, last_up, up, replaced, front):
    why = str(stop) if isinstance(stop, Red) else f"unexpected {type(stop).__name__}"
    row |= {"result": "red", "why": why, "uploaded": uploaded}
    line = f"{row['at']} nightly page: {why}"
    if isinstance(stop, Unsent) and last_up is not None and still_whole(world, log.path.parent / up, gone(replaced, last_up)):
        row |= {"uploaded": False, "last_night": "last night is still up: the upload never reached the site"}   # so the night can be tried again
        line += "; " + row["last_night"]
    elif uploaded and last_up is not None:
        ok, row["last_night"] = way_back(world, log.path.parent / up, [replaced, front.folder if front is not None else None])
        steps.append(("way_back", up, ok))
        line += "; " + row["last_night"]
    alert(alerts, day, line)
    log.write(row)
    return row


def recover(world, kept: Path, alerts: Path, day: str) -> dict:
    """After a run was stopped from outside (a timeout, a cancel): if its upload, of the night or of a rollback, was left without an end, the
    kept night that was up goes back up and is checked. Otherwise nothing."""
    with alone(kept):
        log = Log(kept)
        row = {"day": day, "at": world.now().isoformat(timespec="seconds"), "steps": ["recover"]}
        rows = log.rows()
        if not rows or rows[-1].get("result") != "uploading":   # a red after an upload already went back up in the run itself
            return {**row, "result": "nothing_to_recover"}
        up = night_up(log, kept, day)
        ok, said = False, "SITE MAY BE BROKEN: last night did not go back up"
        if up and (kept / up).is_dir():
            try:
                clear(world, kept, up)
            except Exception:
                pass   # the run that was stopped cleared it before its upload; a broken site is worse than waiting for the list
            ok, said = way_back(world, kept / up, [p for p in (kept / f".{day}" / "canary", kept / f".{day}" / "front") if p.exists()],
                                {f"{rows[-1].get('day')}/index.html"})   # on another machine those folders are gone, and with them the list of what was new
        row |= {"result": "red", "uploaded": True, "why": "the run was stopped during an upload",
                "steps": ["recover", ("way_back", up, ok)]}
        alert(alerts, day, f"{row['at']} nightly page: the run was stopped during an upload; {said}")
        log.write(row)
        return row


def rollback(world, kept: Path, alerts: Path, day: str | None = None, *, force: bool = False) -> dict:
    """Upload a kept night again (default: the one before the one that is up) and check it, without what was taken down since. With the night that
    is up as day, this takes a night or a piece off the site at once.
    force: what is up is not proven first, and the hours before the edition do not hold it back: the one way to repair a broken site."""
    with alone(kept):
        log, nights = Log(kept), kept_nights(kept)
        now = world.now()
        row = {"at": now.isoformat(timespec="seconds"), "steps": ["rollback"]}
        try:
            if not force:
                settled(world, kept, alerts)   # so that the log says what is up
            up = (unchecked(log) or {}).get("day") or log.up()
            if day is None:
                earlier = [p for p in nights if up is None or p.name < up]
                if not earlier:
                    raise Red("no earlier kept night")
                chosen = earlier[-1]
            else:
                chosen = kept / day
                if chosen not in nights:
                    raise Red(f"no kept night {day}")
            row["day"] = chosen.name
            again = chosen.name == up
            if chosen.name in world.away() and not again:
                raise Red("that night was taken down: nothing uploaded")
            if changed := clear(world, kept, chosen.name):
                row["cleared"] = changed
            site = sealed(chosen)
            if not (site / "index.html").exists():
                raise Red("every night of that kept site was taken down: nothing uploaded")
            try:
                left = world.taken_down(site)
            except Red as unread:
                if not again:
                    raise
                left = str(unread)
            if left and not again:
                raise Red(f"music that was taken down is on that kept night's site ({', '.join(left)}): nothing uploaded")
            if left:
                row["taken_down"] = left   # it is up already, and what else was taken down still goes
            if not world.signed_in():
                raise Red("the host tool is not signed in")
            if not force:
                may_upload(world)
            was_up = now_up = kept / up if up and (kept / up).is_dir() else None
            if force:
                row["steps"].append("forced")
                now_up = None
            else:
                if now_up is not None:
                    clear(world, kept, up)
                    sealed(now_up)
                if now_up is None or not is_up(world, now_up):
                    raise Red("what is up is not a kept night: nothing uploaded")
                row["steps"].append(("up_is_known", up))
            start(log, row)
            try:
                # was_up may have been cleared already, so its loose paths are asked for too: they may still answer
                if not back_up(world, chosen, [kept_as(was_up)[1]] if was_up else [], loose(was_up) if was_up else frozenset()):
                    raise Red(f"the kept night {chosen.name} is not on the host as kept")
            except Unseen as blind:
                row |= {"result": "unseen", "was_up": up or chosen.name, "rollback": True, "uploaded": True, "why": f"{blind}: the kept night {chosen.name} was uploaded and could not be checked"}
                log.write(row)
                alert(alerts, chosen.name, f"{row['at']} rollback: {row['why']}")
                return row
            except Exception as failed:
                ok = False
                try:
                    ok = now_up is not None and back_up(world, now_up, [site])
                except Exception:
                    pass
                row["steps"].append(("way_back", up, ok))
                raise Red((str(failed) if isinstance(failed, Red) else f"unexpected {type(failed).__name__}")
                          + ("; the night that was up is back up" if ok else "; SITE MAY BE BROKEN")) from None
            row |= {"result": "rolled_back", "up": chosen.name}
            log.write(row)
            return row
        except Exception as stop:
            why = str(stop) if isinstance(stop, Red) else f"unexpected {type(stop).__name__}"
            row |= {"result": "red", "why": why}
            log.write(row)
            alert(alerts, row.get("day") or now.date().isoformat(), f"{row['at']} rollback: {why}")
            raise Red(why) from None
