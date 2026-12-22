"""The night's page goes up by itself: canary first, then the front, with the way back.

Everything outside (clock, store, builder, host) comes through World, so the tests can stand in for each part.
The site that is up is always one kept folder, sealed: kept/DATE/site with kept/DATE/SEAL. The log says which one is up.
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
from src.sound.listen_page import PRIVACY_LINES, _privacy_body

KEEP = 7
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
        rest = CREDIT.sub("", listed.removeprefix(CREDITS)).lstrip("\n")
        (into / "LICENCES.txt").write_text(CREDITS + "\n".join(credits[night] for night in sorted(credits, reverse=True)) + "\n" + rest, "utf-8")
    quiet, music = (_privacy_body(PRIVACY_LINES[plays]) for plays in (False, True))
    for side in (into, other):   # tonight's page is always in the builder's present words; an older one may not be
        page = (side / "privacy/index.html").read_text("utf-8").replace(quiet, music)
        if "Jamendo" in page:
            (into / "privacy/index.html").write_text(page, "utf-8")
            return
    raise Red("a night has music and no privacy page names its host")


SIZE_WATCH = 500_000_000   # the site grows by one night a day; past this the night's row says so


def of_a_night(path: str, nights) -> bool:
    return "/" in path and path.split("/", 1)[0] in nights


def front_night(site: Path) -> str | None:
    """The night that the front page shows."""
    front = (site / "index.html").read_bytes()
    return next((page.parent.name for page in site.glob("*-*-*/index.html") if page.read_bytes() == front), None)


def carried(front: Path, last: Path, day: str, into: Path, away=frozenset()) -> None:
    """Tonight's front with every night and marked file of the site that is up: no past /DATE/ page is dropped but a night taken down (away).
    Tonight's own night is the builder's; a marked file with one name and two contents is refused."""
    keep_copy(front, into)
    mine, old = files(front), files(last)
    for path, data in old.items():
        top = path.split("/", 1)[0]
        is_night = len(top) == 10 and top[4] == "-" and top != day and "/" in path
        if not (is_night or path.startswith("a/")) or of_a_night(path, away):
            continue
        if path in mine:
            if mine[path] != data and path.startswith("a/"):
                raise Red(f"a marked file has one name and two contents: {path}")
            continue
        (into / path).parent.mkdir(parents=True, exist_ok=True)
        (into / path).write_bytes(data)
    for_all_nights(into, last)


def keep_copy(source: Path, into: Path) -> None:
    shutil.copytree(source, into, ignore=lambda d, names: [n for n in names if n == HOST_TOOL])


def union(last: Path, tonight: Path, day: str, into: Path, away=frozenset()) -> list[str]:
    """Last night's site with tonight's night folder and its marked files beside it, and without the nights taken down (away). Returns the paths
    that are tonight's."""
    if into.exists():
        raise Red("the canary folder is there already")
    keep_copy(last, into)
    for night in away:
        shutil.rmtree(into / night, ignore_errors=True)
    old, new, added = files(last), files(tonight), []
    if day + "/index.html" not in new:
        raise Red("tonight's folder has no page of its night")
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


def keep(kept: Path, day: str, folder: Path) -> Path:
    """Tonight's site into kept/day with its seal, in one rename."""
    fresh = kept / f".{day}-new"
    shutil.rmtree(fresh, ignore_errors=True)
    (fresh).mkdir(parents=True)
    keep_copy(folder, fresh / "site")
    (fresh / "SEAL").write_text(seal(fresh / "site"))
    shutil.rmtree(kept / day, ignore_errors=True)
    os.replace(fresh, kept / day)
    return kept / day / "site"


def sealed(night: Path) -> Path:
    """A kept night's site, only when it is still as it was sealed."""
    site, mark = night / "site", night / "SEAL"
    if not mark.exists() or seal(site) != mark.read_text().strip():
        raise Red(f"the kept night {night.name} is not as it was sealed")
    return site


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


def unfinished(rows: list[dict]) -> bool:
    """An upload started and not ended green or back up: a red after an upload, or an 'uploading' line with no end after it. A red that says
    that nothing was uploaded ends a start: no try gets that far while an earlier one is open."""
    started = False
    for r in rows:
        if r.get("result") == "uploading":
            started = True
        elif r.get("result") in UP_RESULTS or r.get("result") == "red" and r.get("uploaded") is False:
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


def night(world, kept: Path, day: str, alerts: Path, *, upload: bool = True, last_try: dt.time = LAST_TRY) -> dict:
    """One try for the night of day. Returns the log row (also written). upload=False stops after the walk (rehearsal)."""
    try:
        with alone(kept):
            return _night(world, kept, day, alerts, upload, last_try)
    except Red as held:
        if "lock" not in str(held):
            raise
        row = {"day": day, "at": world.now().isoformat(timespec="seconds"), "steps": [], "result": "red", "why": str(held)}
        Log(kept).write(row)
        alert(alerts, day, f"{row['at']} nightly page: {held}")
        return row


def made(world, day: str, half, work: Path) -> Built:
    """Tonight's page, built and walked: with its piece when it has one that may go out, else without music. Whatever fails with the
    piece, the page is made again without it."""
    if piece := world.piece(day, work / "music"):
        try:
            built = world.build(day, half, work / "out", piece)
            world.walk(built)
            return built
        except Exception as fault:
            world.music = "left out: " + (str(fault) if isinstance(fault, Red) else type(fault).__name__)
    built = world.build(day, half, work / "out-quiet", [])      # Red on any refusal or NOT READY
    world.walk(built)                                           # Red on any fault
    return built


def _night(world, kept, day, alerts, upload, last_try):
    log, now, steps = Log(kept), world.now(), []
    row = {"day": day, "at": now.isoformat(timespec="seconds"), "steps": steps}
    earlier = log.of(day)
    if log.broken:
        row["log_broken"] = log.broken   # a cut line in the log (a crash mid-write) was skipped; the night's record says so
    if upload and any(r.get("result") in ("green", "recovered") for r in earlier):
        return {**row, "result": "already_done"}
    if upload and unfinished(earlier):
        return {**row, "result": "blocked", "why": "an upload this morning did not end green: a person looks first"}
    work = kept / (f".{day}" + ("" if upload else "-rehearsal"))
    last_up, uploaded = None, False
    try:
        if not world.edition_ready(day):
            if now.time() < last_try:
                row["result"] = "waiting"
                log.write(row)
                return row
            raise Red("no edition on main by 07:13")
        steps.append("edition")
        if upload:   # a rehearsal seals nothing
            try:
                row["seal"] = world.seal(day)          # the holdout's seal comes before anything reads the night, and never stops the page
            except Exception as fault:
                row["seal"] = f"failed {type(fault).__name__}"
        if upload:
            if (kept / day).is_dir() and world.live_equals(sealed(kept / day), None):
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
        built = made(world, day, half, work)
        for said in ("composed", "fallback", "music"):
            if getattr(world, said, None):
                row[said] = getattr(world, said)
        steps += [("built", built.name, built.seal), "walk"]
        if not upload:
            row["result"] = "walked"
            log.write(row)
            return row
        up = log.up() or ([p.name for p in kept_nights(kept) if p.name < day] or [None])[-1]
        if up is None or not (kept / up).is_dir():
            raise Red("no kept folder of the night that is up: the job cannot know what is up")
        last_up = sealed(kept / up)
        unknown = [] if (last_up / day / "index.html").exists() else [day + "/index.html"]   # tonight's page up, but not in the kept night: unknown
        still = [path for path in files(last_up) if not of_a_night(path, away)]   # a night taken down may be gone from the host already
        if not world.live_equals(last_up, still, absent=unknown, rounds=1):
            raise Red(f"what is up is not the kept night {up}: nothing uploaded")
        if front_night(last_up) in away and not world.front_switch():
            raise Red("the front page is a night that was taken down: a rollback comes first")
        steps.append(("up_is_known", up))
        may_upload(world)
        canary = work / "canary"
        tonight = union(last_up, built.folder, day, canary, away)
        canary_seal = seal(canary)
        if canary_seal == seal(last_up) and not world.front_switch():
            row |= {"result": "green", "up": up, "uploaded": False, "why": "nothing new: what is up already holds tonight's page"}
            log.write(row)
            return row
        alert(alerts, day, f"{row['at']} nightly page: uploading; if no later line says green or back up, a person looks")
        start(log, row)
        uploaded = True
        world.upload(canary)
        if not world.live_equals(canary, None, absent=gone(last_up, canary)):
            raise Red("the canary is not on the host as made")
        steps.append(("canary", canary_seal, len(tonight)))
        if world.front_switch():
            may_upload(world)
            world.verify(built)                                     # the builder's own seal, right before the upload
            front = work / "front"
            carried(built.folder, last_up, day, front, away)
            front_built = Built(front, built.name, built.seal)
            world.upload(front)
            if not world.check_front(built, front) or not world.live_equals(front, None, absent=gone(canary, front)):
                raise Red("the front is not on the host as sealed")
            steps.append("front")
            kept_site = keep(kept, day, front)
        else:
            steps.append("front_off")
            kept_site = keep(kept, day, canary)
        sizes = [p.stat().st_size for p in kept_site.rglob("*") if p.is_file()]
        row |= {"site_files": len(sizes), "site_bytes": sum(sizes)}
        if missing := uncredited(kept_site):
            row["uncredited"] = missing
        try:
            if withdrawn := world.taken_down(kept_site):
                row["taken_down"] = withdrawn
        except Red as unread:
            row["taken_down"] = str(unread)
        if sum(sizes) > SIZE_WATCH:
            row["size_watch"] = f"the site is {sum(sizes) // 1_000_000} MB"
        row |= {"result": "green", "up": day, "uploaded": True}
        log.write(row)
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


def back_up(world, last_up: Path, replaced: list[Path]) -> bool:
    """Last night's kept site up again, checked: all its files as kept but the nights taken down since, and none of the replaced folders' own
    files left. A list of take-downs that cannot be read does not leave a broken site up. A front page that was taken down stays down."""
    try:
        away = world.away()
    except Exception:
        away = frozenset()
    if away and front_night(last_up) in away:
        return False
    with tempfile.TemporaryDirectory(prefix="way-back-") as made:
        site = last_up
        if any((last_up / night).is_dir() for night in away):
            site = Path(made) / "site"
            keep_copy(last_up, site)
            for night in away:
                shutil.rmtree(site / night, ignore_errors=True)
        world.upload(site)
        absent = sorted({p for folder in (*replaced, last_up) if folder is not None and folder.exists() for p in gone(folder, site)})
        return world.live_equals(site, None, absent=absent)


def _stopped(world, log, alerts, day, row, steps, stop, uploaded, last_up, up, replaced, front):
    why = str(stop) if isinstance(stop, Red) else f"unexpected {type(stop).__name__}"
    row |= {"result": "red", "why": why, "uploaded": uploaded}
    line = f"{row['at']} nightly page: {why}"
    if uploaded and last_up is not None:
        ok = False
        try:
            ok = back_up(world, last_up, [replaced, front.folder if front is not None else None])
        except Exception:
            pass
        steps.append(("way_back", up, ok))
        line += "; last night is back up" if ok else "; SITE MAY BE BROKEN: last night did not go back up"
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
        up = log.up() or ([p.name for p in kept_nights(kept) if p.name < day] or [None])[-1]
        ok = False
        try:
            last_up = sealed(kept / up) if up and (kept / up).is_dir() else None
            if last_up is not None:
                ok = back_up(world, last_up, [p for p in (kept / f".{day}" / "canary", kept / f".{day}" / "front") if p.exists()])
        except Exception:
            ok = False
        row |= {"result": "red", "uploaded": True, "why": "the run was stopped during an upload",
                "steps": ["recover", ("way_back", up, ok)]}
        alert(alerts, day, f"{row['at']} nightly page: the run was stopped during an upload"
              + ("; last night is back up" if ok else "; SITE MAY BE BROKEN: last night did not go back up"))
        log.write(row)
        return row


def rollback(world, kept: Path, alerts: Path, day: str | None = None, *, force: bool = False) -> dict:
    """Upload a kept night again (default: the one before the one that is up) and check it.
    force: what is up is not proven first, and the hours before the edition do not hold it back: the one way to repair a broken site."""
    with alone(kept):
        log, nights = Log(kept), kept_nights(kept)
        now = world.now()
        row = {"at": now.isoformat(timespec="seconds"), "steps": ["rollback"]}
        try:
            if day is None:
                up = log.up()
                earlier = [p for p in nights if up is None or p.name < up]
                if not earlier:
                    raise Red("no earlier kept night")
                chosen = earlier[-1]
            else:
                chosen = kept / day
                if chosen not in nights:
                    raise Red(f"no kept night {day}")
            row["day"] = chosen.name
            site = sealed(chosen)
            if held := sorted(night for night in world.away() if (site / night).is_dir()):
                raise Red(f"the kept site holds a night that was taken down ({', '.join(held)}): nothing uploaded")
            if withdrawn := world.taken_down(site):
                raise Red(f"music that was taken down is on that kept night's site ({', '.join(withdrawn)}): nothing uploaded")
            if not world.signed_in():
                raise Red("the host tool is not signed in")
            if not force:
                may_upload(world)
            up = log.up()
            now_up = sealed(kept / up) if up and (kept / up).is_dir() else None
            if force:
                row["steps"].append("forced")
                now_up = None
            elif now_up is None or not world.live_equals(now_up, None, rounds=1):
                raise Red("what is up is not a kept night: nothing uploaded")
            else:
                row["steps"].append(("up_is_known", up))
            start(log, row)
            try:
                if not back_up(world, site, [now_up]):
                    raise Red(f"the kept night {chosen.name} is not on the host as kept")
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
