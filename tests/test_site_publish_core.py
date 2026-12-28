"""The night's publish core against a host that is a dict: each upload replaces all of it. Fakes only."""
import datetime as dt
import fcntl
from pathlib import Path
import shutil

import pytest

from src.site_publish import nightly
from src.site_publish.nightly import Built, Red
from src.sound.listen_page import PRIVACY_LINES, _privacy_body

ET = dt.timezone(dt.timedelta(hours=-5))
MORNING = dt.datetime(2026, 12, 20, 5, 13, tzinfo=ET)


def site(root: Path, day: str, word: str) -> Path:
    for path, text in {"index.html": f"front {day} {word}", ".htaccess": "rules", f"{day}/index.html": f"page {day} {word}",
                       f"{day}/plate.webp": f"plate {day}", f"a/style.{day.replace('-', '')[-10:].rjust(10, '0')}.css": "css " + day}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return root


SHARED = (".htaccess", "LICENCES.txt", "privacy/index.html")
MUSIC_RULE = "https://prod-1.storage.jamendo.com"


def music_site(root: Path, day: str, music: bool, word="tonight") -> Path:
    """One night as the builder makes it: the three files of the whole site speak for this night alone."""
    site(root, day, word)
    credit = f"{day}  Piece of {day}\n  by A Maker, CC BY 4.0 https://creativecommons.org/licenses/by/4.0/\n  Jamendo: https://www.jamendo.com/track/{day[-2:]}\n\n"
    player = '<audio src="https://prod-1.storage.jamendo.com/?trackid=1&format=mp32">' if music else ""
    for path in ("index.html", f"{day}/index.html"):
        (root / path).write_text(f"page {day} {word} {player}")
    source = MUSIC_RULE if music else "'none'"
    (root / ".htaccess").write_text(f"""Policy "default-src 'self'; media-src {source}; object-src 'none'"\n""")
    (root / "LICENCES.txt").write_text(("Music on this site\n\n" + credit if music else "") + "Photographs: Unsplash, credited on each page.\nTypefaces: SIL\n")
    (root / "privacy").mkdir(exist_ok=True)
    (root / "privacy/index.html").write_text(_privacy_body(PRIVACY_LINES[music]), "utf-8")
    return root


class World:
    """The host is a dict: each upload replaces all of it, as hostinger up does. live_equals looks only at what a visitor can ask for, as the real one."""
    checked_from = "GitHub"
    choice = asked = "taken"   # somebody chose the night's page

    def __init__(self, tmp, clock=MORNING, edition=True, front=True):
        self.tmp, self.clock, self.edition, self.front = tmp, clock, edition, front
        self.host, self.uploads, self.signed, self.address, self.stored = {}, [], True, "https://images.unsplash.com/photo-1", 0
        self.half_red = self.build_red = self.walk_red = False
        self.builds, self.spoils = [], None   # spoils: the step that a piece breaks
        self.break_upload = None   # "drop:<path>" loses a file on the next upload; "raise" fails the next upload halfway

    def now(self): return self.clock
    def edition_ready(self, day): return self.edition
    def signed_in(self): return self.signed
    def photo_address(self, day): return self.address
    def front_switch(self): return self.front
    def away(self): return frozenset(getattr(self, "taken", ()))
    def verify(self, built): pass

    def drop_choice(self):
        had, self.choice = self.choice == "taken", self.choice and "not taken: the walk"
        return had

    def keep_choice(self):
        self.choice = self.asked

    def seal(self, day):
        self.sealed_at = len(self.uploads), getattr(self, "halved", False)
        if getattr(self, "seal_fault", None):
            raise self.seal_fault
        return "sealed"

    def store_photo_address(self, day):
        self.stored += 1
        self.address = self.address or "https://images.unsplash.com/photo-stored"

    def make_half(self, day, address, out):
        self.halved = True
        if self.half_red:
            raise Red("the half does not give main's plates")
        out.write_text("{}")
        return out

    def piece(self, day, folder):
        plays = getattr(self, "tonight_plays", False)
        self.music = "yes" if plays else "quiet: none_fits"
        return ["--track", "x"] if plays else []

    def build(self, day, half, out, piece):
        self.builds.append(bool(piece))
        if self.build_red or piece and self.spoils == "build":
            raise Red("refused: the page is over the contract")
        if piece and self.spoils == "hang":
            raise TimeoutError("a private text")
        name = "PAGE" if piece else "QUIET"
        if hasattr(self, "tonight_plays"):
            quiet = music_site(out / "QUIET", day, False) if piece and getattr(self, "makes_quiet", False) else None
            return Built(music_site(out / name, day, bool(piece)), name, "seal", quiet)
        return Built(site(out / name, day, "tonight"), name, "seal")

    def walk(self, built):
        if self.walk_red or self.choice == "taken" and getattr(self, "choice_breaks_the_walk", False) or built.name == "PAGE" and self.spoils == "walk":
            raise Red("walk: a host outside the two named")

    def upload(self, folder):
        self.uploads.append(folder.name)
        broken, self.break_upload = self.break_upload, None
        self.host = nightly.files(folder)
        if broken == "raise":
            self.host = dict(list(self.host.items())[:1])
            raise TimeoutError("the upload stopped halfway")
        if broken:
            self.host.pop(broken.split(":", 1)[1], None)

    def live_equals(self, folder, paths, absent=(), rounds=3):
        mine = nightly.files(folder)
        here = all(self.host.get(p) == mine.get(p) for p in nightly.served(mine if paths is None else paths))
        return here and not any(p in self.host for p in absent)

    def check_front(self, built, front):
        assert nightly.files(front).items() >= {p: d for p, d in nightly.files(built.folder).items() if p not in SHARED}.items()
        return self.live_equals(front, None)

    def taken_down(self, site):
        return [night for night in getattr(self, "withdrawn", ()) if night in nightly.playing(site)]


def seed(kept, day="2026-12-19"):
    nightly.keep(kept, day, site(kept.parent / ("src-" + day), day, "last"))


@pytest.fixture
def kept(tmp_path):
    k = tmp_path / "kept"
    seed(k)
    return k


def page_with(kept, day, marks):
    """A kept night whose page has these marks."""
    folder = site(kept.parent / ("src-" + day), day, "last")
    (folder / day / "index.html").write_text(f"<html {marks}>")
    nightly.keep(kept, day, folder)


def test_the_last_arrangement_is_of_the_page_that_is_up_else_of_the_newest_one_before_the_night(tmp_path, kept):
    page_with(kept, "2026-12-17", 'data-place="above" data-side="left"')
    page_with(kept, "2026-12-20", 'data-drawing="under"')
    page_with(kept, "2026-12-22", 'data-drawing="sky"')
    assert nightly.last_arrangement(kept, "2026-12-21", "2026-12-20") == "under, centre"
    assert nightly.last_arrangement(kept, "2026-12-21", "2026-12-17") == "above, left"     # rolled back: a visitor sees the 17th
    assert nightly.last_arrangement(kept, "2026-12-21", None) == "under, centre"           # nothing in the log, and the 22nd comes later
    assert nightly.last_arrangement(kept, "2026-12-20", "2026-12-20") is None              # made again: the 19th before it says nothing
    (kept / "2026-12-20/site/2026-12-20/index.html").write_text('<html data-drawing="sky">')
    assert nightly.last_arrangement(kept, "2026-12-21", "2026-12-20") is None              # not as it was sealed
    assert nightly.last_arrangement(tmp_path / "none", "2026-12-20", None) is None


def test_the_night_is_built_with_the_last_arrangement_in_hand(tmp_path, kept):
    page_with(kept, "2026-12-18", 'data-drawing="free"')
    world = World(tmp_path)
    build, seen = world.build, []
    world.build = lambda *words: seen.append(world.before) or build(*words)
    nightly.Log(kept).write({"day": "2026-12-18", "result": "green", "up": "2026-12-18"})
    nightly.night(world, kept, "2026-12-20", tmp_path / "alerts", upload=False)
    assert seen == ["in the drawing, free"]


def up(day, night=None, kind=None, result="green"):
    return {"day": day, "result": result, "up": night or day, **({"kind": kind} if kind else {})}


@pytest.mark.parametrize("rows, day, seen", [
    ([], "2026-12-20", (None, None)),
    ([up("2026-12-18", kind="A"), {"day": "2026-12-19", "result": "red", "up": "2026-12-19", "kind": "B"}], "2026-12-20", ("2026-12-18", "A")),   # the 19th never went up
    ([up("2026-12-17", kind="A"), up("2026-12-18", kind="B"), up("2026-12-18", "2026-12-17", "B", "rolled_back")], "2026-12-20", ("2026-12-17", "A")),
    ([up("2026-12-17", kind="A"), up("2026-12-18", kind="B"), up("2026-12-17", result="rolled_back")], "2026-12-20", ("2026-12-17", "A")),   # by a person: the row names the page that is back
    ([up("2026-12-18", kind="B"), up("2026-12-20", kind="C")], "2026-12-20", ("2026-12-18", "B")),                                # made again
    ([up("2026-12-18", kind="B"), up("2026-12-20", kind="C"), up("2026-12-17", kind="A")], "2026-12-20", ("2026-12-17", "A")),       # up again after another one
    ([up("2026-12-18")], "2026-12-20", ("2026-12-18", None)),
])
def test_the_log_says_which_page_a_visitor_saw_before_this_night(tmp_path, rows, day, seen):
    log = nightly.Log(tmp_path / "log")
    for row in rows:
        log.write(row)
    assert log.seen_before(day, frozenset()) == seen


def test_a_page_that_was_taken_down_is_not_the_one_seen_last(tmp_path):
    log = nightly.Log(tmp_path / "log")
    for row in (up("2026-12-18", kind="A"), up("2026-12-19", kind="B")):
        log.write(row)
    assert log.seen_before("2026-12-20", {"2026-12-19"}) == ("2026-12-18", "A")


def test_a_page_of_the_kind_that_was_seen_last_leaves_that_page_up(tmp_path, kept):
    world = World(tmp_path)
    up_now(world, kept)
    nightly.Log(kept).write(up("2026-12-19", kind="a drawing"))
    world.tonight_plays, world.choice, before = True, nightly.SAME_KIND + "a drawing", dict(world.host)
    row = go(world, kept, tmp_path)
    assert world.seen_before == ("2026-12-19", "a drawing") and world.uploads == [] and world.host == before
    assert (row["result"], row["why"]) == ("held", "the chosen page was not taken: like the page before, a drawing")
    assert len(world.builds) == 1   # its piece is not blamed for it


def test_the_job_leaves_out_a_page_that_was_taken_down(tmp_path, kept):
    world = World(tmp_path)
    up_now(world, kept)
    for row in (up("2026-12-19", kind="a drawing"), up("2026-12-18", kind="another")):
        nightly.Log(kept).write(row)
    world.taken = ["2026-12-18"]
    go(world, kept, tmp_path)
    assert world.seen_before == ("2026-12-19", "a drawing")


def test_the_row_of_a_page_that_went_up_says_its_kind(tmp_path, kept):
    world = World(tmp_path)
    up_now(world, kept)
    world.kind, world.repeat = "a drawing", "like the page before, asked for by name"
    row = go(world, kept, tmp_path)
    assert (row["kind"], row["repeat"]) == (world.kind, world.repeat) and nightly.Log(kept).seen_before("2026-12-21", frozenset()) == ("2026-12-20", "a drawing")


def test_a_chosen_page_that_always_fails_its_walk_ends_as_the_usual_one_without_the_piece(tmp_path):
    world = World(tmp_path)
    world.tonight_plays, world.choice, walks = True, "taken", []
    world.walk = lambda built: walks.append(built.name) or world.choice == "taken" and (_ for _ in ()).throw(Red("walk"))
    built = nightly.made(world, "2026-12-20", None, tmp_path / "work")
    assert walks == ["PAGE", "PAGE", "QUIET", "QUIET"] and built.name == "QUIET" and world.choice == "not taken: the walk"


def test_a_fault_of_the_piece_does_not_cost_the_night_its_chosen_page(tmp_path):
    world = World(tmp_path)
    world.tonight_plays, world.choice, world.asked, walks = True, "taken", "taken", []
    world.walk = lambda built: walks.append((built.name, world.choice)) or built.name == "PAGE" and (_ for _ in ()).throw(Red("walk"))
    built = nightly.made(world, "2026-12-20", None, tmp_path / "work")
    assert walks == [("PAGE", "taken"), ("PAGE", "not taken: the walk"), ("QUIET", "taken")] and built.name == "QUIET" and world.music == "left out: walk"


def test_the_row_says_only_what_belongs_to_the_page_that_was_built_last(tmp_path):
    row, world = {"choice": "taken", "turn": "an old word", "fallback": "an old word"}, World(tmp_path)
    world.choice, world.turn, world.music = None, "another arrangement than the last page", "off"
    nightly.tell(row, world)
    assert row == {"turn": "another arrangement than the last page", "music": "off"}


def up_now(world, kept, day="2026-12-19"):
    world.host = nightly.files(nightly.sealed(kept / day))


def go(w, kept, tmp_path, **kw):
    return nightly.night(w, kept, "2026-12-20", tmp_path / "alerts", **kw)


def test_a_green_night_puts_the_canary_then_the_front_and_keeps_the_folder_sealed(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    row = go(w, kept, tmp_path)
    assert row["result"] == "green" and w.uploads == ["canary", "front"]
    assert w.host == nightly.files(nightly.sealed(kept / "2026-12-20")) and b"tonight" in w.host["index.html"]
    assert nightly.Log(kept).up() == "2026-12-20" and not (tmp_path / "alerts" / "ALERT-2026-12-20.txt").exists()


def test_the_canary_keeps_last_nights_front_and_adds_tonights_night(tmp_path, kept):
    w = World(tmp_path, front=False); up_now(w, kept)
    row = go(w, kept, tmp_path)
    assert row["result"] == "green" and w.uploads == ["canary"] and "front_off" in row["steps"]
    assert w.host["index.html"] == b"front 2026-12-19 last" and w.host["2026-12-20/index.html"] == b"page 2026-12-20 tonight"


def test_a_late_edition_waits_then_is_red_at_the_last_try(tmp_path, kept):
    w = World(tmp_path, edition=False); up_now(w, kept)
    assert go(w, kept, tmp_path)["result"] == "waiting"
    w.clock = dt.datetime(2026, 12, 20, 7, 14, tzinfo=ET)
    row = go(w, kept, tmp_path)
    assert row["result"] == "red" and "no edition" in row["why"] and w.uploads == []
    assert (tmp_path / "alerts" / "ALERT-2026-12-20.txt").exists()


@pytest.mark.parametrize("fault", ["half_red", "build_red", "walk_red"])
def test_a_fault_before_the_upload_uploads_nothing(tmp_path, kept, fault):
    w = World(tmp_path); up_now(w, kept); setattr(w, fault, True)
    row = go(w, kept, tmp_path)
    assert row["result"] == "red" and w.uploads == [] and w.host == nightly.files(kept / "2026-12-19" / "site")


def test_a_canary_that_does_not_arrive_puts_last_night_back(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.break_upload = "drop:2026-12-20/plate.webp"
    row = go(w, kept, tmp_path)
    assert row["result"] == "red" and w.uploads == ["canary", "site"] and ("way_back", "2026-12-19", True) in row["steps"]
    assert w.host == nightly.files(kept / "2026-12-19" / "site")
    assert "last night is back up" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()


def test_an_upload_that_fails_halfway_puts_last_night_back_and_says_so(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.break_upload = "raise"
    row = go(w, kept, tmp_path)
    assert row["result"] == "red" and row["why"] == "unexpected TimeoutError" and w.host == nightly.files(kept / "2026-12-19" / "site")


def test_when_the_way_back_fails_too_the_alert_says_the_site_may_be_broken(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    real = w.upload

    def upload(folder):
        real(folder)
        w.host.pop("index.html", None)
    w.upload = upload
    go(w, kept, tmp_path)
    assert "SITE MAY BE BROKEN" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()


def test_a_front_that_does_not_arrive_puts_last_night_back(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    w.check_front = lambda built: False
    row = go(w, kept, tmp_path)
    assert row["result"] == "red" and w.uploads[-1] == "site" and w.host == nightly.files(kept / "2026-12-19" / "site")
    assert not (kept / "2026-12-20").exists() and nightly.Log(kept).up() is None


def test_after_a_red_with_an_upload_later_starts_wait_for_a_person(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.break_upload = "drop:2026-12-20/plate.webp"
    go(w, kept, tmp_path)
    w.uploads.clear()
    assert go(w, kept, tmp_path)["result"] == "blocked" and w.uploads == []


def test_an_unexpected_error_still_writes_the_log_and_the_alert(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    w.edition_ready = lambda day: (_ for _ in ()).throw(ValueError("the feed is not JSON"))
    row = go(w, kept, tmp_path)
    assert row["result"] == "red" and row["why"] == "unexpected ValueError" and nightly.Log(kept).of("2026-12-20")
    assert "unexpected ValueError" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()


def test_signed_out_or_something_unknown_up_means_nothing_is_uploaded(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.signed = False
    assert "not signed in" in go(w, kept, tmp_path)["why"] and w.uploads == []
    w = World(tmp_path); w.host = {"index.html": b"Coming soon."}
    assert "not the kept night" in go(w, kept, tmp_path)["why"] and w.uploads == []


def test_a_kept_folder_that_changed_since_its_seal_is_never_uploaded(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    (kept / "2026-12-19" / "site" / ".DS_Store").write_text("finder")
    assert "not ours" in go(w, kept, tmp_path)["why"] and w.uploads == []
    (kept / "2026-12-19" / "site" / ".DS_Store").unlink()
    (kept / "2026-12-19" / "site" / "index.html").write_text("changed")
    assert "not as it was sealed" in nightly.night(w, kept, "2026-12-21", tmp_path / "alerts")["why"] and w.uploads == []


def test_the_host_tools_own_folder_is_neither_kept_nor_compared(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    (kept / "2026-12-19" / "site" / ".hostinger").mkdir()
    (kept / "2026-12-19" / "site" / ".hostinger" / "site.json").write_text("{}")
    assert go(w, kept, tmp_path)["result"] == "green" and not (kept / "2026-12-20" / "site" / ".hostinger").exists()


def test_a_missing_photo_address_is_stored_and_an_existing_one_never(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.address = None
    assert go(w, kept, tmp_path)["result"] == "green" and w.stored == 1
    w2 = World(tmp_path); w2.host = w.host
    nightly.night(w2, kept, "2026-12-21", tmp_path / "alerts")
    assert w2.stored == 0


def test_a_night_already_done_does_nothing(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    go(w, kept, tmp_path)
    w.uploads.clear()
    assert go(w, kept, tmp_path)["result"] == "already_done" and w.uploads == []


def made_again(w, kept, tmp_path, word="repaired"):
    """The night is up, and then the page is built with another word in it."""
    if nightly.Log(kept).up() != "2026-12-20":
        go(w, kept, tmp_path)
    w.uploads.clear()
    w.build = lambda day, half, out, piece: Built(site(out / "PAGE", day, word), "PAGE", "seal")
    return go(w, kept, tmp_path, again=True)


def test_the_night_that_is_up_is_made_again_on_a_persons_word(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    row = made_again(w, kept, tmp_path)
    assert row["result"] == "green" and row["again"] and w.uploads == ["canary", "front"]
    assert w.host["index.html"] == b"front 2026-12-20 repaired" and w.host["2026-12-20/index.html"] == b"page 2026-12-20 repaired"
    assert w.host["2026-12-19/index.html"] == b"page 2026-12-19 last"
    assert w.host == nightly.files(nightly.sealed(kept / "2026-12-20")) and nightly.Log(kept).up() == "2026-12-20"
    w.uploads.clear()
    assert go(w, kept, tmp_path)["result"] == "already_done" and w.uploads == []


@pytest.mark.parametrize("front", [True, False])
def test_the_front_page_is_never_an_older_night_while_a_night_is_made_again(tmp_path, kept, front):
    w = World(tmp_path); up_now(w, kept)
    w.front, w.tonight_plays = front, False   # so the builder's front page is the night's own page, as the real one makes it
    go(w, kept, tmp_path)
    before, seen, upload = w.host["index.html"], [], w.upload
    w.upload = lambda folder: upload(folder) or seen.append(w.host["index.html"])
    w.build = lambda day, half, out, piece: Built(music_site(out / "QUIET", day, False, "repaired"), "QUIET", "seal")
    assert go(w, kept, tmp_path, again=True)["result"] == "green"
    if front:
        assert seen == [b"page 2026-12-20 repaired "] * 2
    else:       # the switch of the front page is off: it stays the one that was there
        assert seen == [before] == [b"front 2026-12-19 last"]


def test_a_night_made_again_that_nobody_could_check_is_put_right_as_the_new_one(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    go(w, kept, tmp_path)
    see, w.live_equals = w.live_equals, lambda folder, *more, **words: see(folder, *more, **words) if not w.uploads else (_ for _ in ()).throw(nightly.Unseen("no answer"))
    assert made_again(w, kept, tmp_path)["result"] == "unseen"
    w.live_equals = see
    w.host.pop("2026-12-20/plate.webp", None)
    assert go(w, kept, tmp_path)["result"] == "already_done"      # a plain start leaves a night that is done alone
    row = nightly.night(w, kept, "2026-12-21", tmp_path / "alerts")
    assert row["result"] == "green" and w.host["2026-12-20/index.html"] == b"page 2026-12-20 repaired" and "2026-12-20/plate.webp" in w.host


def test_a_night_made_again_that_does_not_arrive_gives_way_to_the_one_that_was_up(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    go(w, kept, tmp_path)
    was = dict(w.host)
    w.break_upload = "drop:2026-12-20/plate.webp"
    row = made_again(w, kept, tmp_path)
    assert row["result"] == "red" and w.host == was == nightly.files(nightly.sealed(kept / "2026-12-20"))
    assert "last night is back up" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()


@pytest.mark.parametrize("up", ["2026-12-19", "2026-12-21"])
def test_only_the_night_that_is_up_is_made_again(tmp_path, kept, up):
    w = World(tmp_path); up_now(w, kept)
    if up == "2026-12-21":
        go(w, kept, tmp_path)
        nightly.night(w, kept, up, tmp_path / "alerts")
    w.uploads.clear()
    row = go(w, kept, tmp_path, again=True)
    assert row["result"] == "red" and "only the night that is up" in row["why"] and w.uploads == []


def test_a_night_made_again_with_another_piece_credits_that_piece_alone(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.tonight_plays = True
    for path, data in nightly.files(music_site(tmp_path / "first", "2026-12-19", False)).items():
        w.host[path] = data
    nightly.keep(kept, "2026-12-19", tmp_path / "first")
    assert go(w, kept, tmp_path)["result"] == "green"
    build = w.build

    def other(day, half, out, piece):
        built = build(day, half, out, piece)
        listed = built.folder / "LICENCES.txt"
        listed.write_text(listed.read_text().replace("Piece of", "Other piece of"))
        return built
    w.build = other
    assert go(w, kept, tmp_path, again=True)["result"] == "green"
    assert w.host["LICENCES.txt"].count(b"Other piece of 2026-12-20") == 1 and b"  Piece of 2026-12-20" not in w.host["LICENCES.txt"]


def test_a_run_that_stopped_after_its_upload_is_recovered_without_a_second_upload(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    go(w, kept, tmp_path)
    log = kept / "LOG.jsonl"
    log.write_text("\n".join(line for line in log.read_text().splitlines() if '"2026-12-20"' not in line) + "\n")
    w.uploads.clear()
    assert go(w, kept, tmp_path)["result"] == "recovered" and w.uploads == []


def test_a_second_run_at_the_same_time_is_refused(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    with open(kept / ".lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        row = go(w, kept, tmp_path)
    assert row["result"] == "red" and "lock" in row["why"] and w.uploads == []
    assert "lock" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()


def test_a_rehearsal_stops_after_the_walk_and_uploads_nothing(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    row = go(w, kept, tmp_path, upload=False)
    assert row["result"] == "walked" and w.uploads == [] and not (kept / "2026-12-20").exists()
    assert go(w, kept, tmp_path)["result"] == "green"


def test_the_night_is_sealed_first_and_a_failed_seal_never_stops_the_page(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    row = go(w, kept, tmp_path)
    assert row["seal"] == "sealed" and w.sealed_at == (0, False)
    w2 = World(tmp_path); w2.host = w.host; w2.seal_fault = OSError("store down")
    row = nightly.night(w2, kept, "2026-12-21", tmp_path / "alerts")
    assert row["result"] == "green" and row["seal"] == "failed OSError"


def test_a_late_edition_is_not_sealed(tmp_path, kept):
    w = World(tmp_path, edition=False); up_now(w, kept)
    assert "seal" not in go(w, kept, tmp_path) and not hasattr(w, "sealed_at")


def front_off_green(tmp_path, kept):
    w = World(tmp_path, front=False); up_now(w, kept)
    assert go(w, kept, tmp_path)["result"] == "green"
    return w


def test_a_way_back_that_did_not_happen_is_not_called_back_up(tmp_path, kept):
    w = World(tmp_path, front=False); up_now(w, kept)
    real = w.upload
    calls = []

    def upload(folder):
        calls.append(folder.name)
        if len(calls) == 1:
            real(folder)       # the canary goes up; the way back silently does nothing
    w.upload = upload
    nightly_keep = nightly.keep
    nightly.keep = lambda *a: (_ for _ in ()).throw(OSError("disk"))
    try:
        go(w, kept, tmp_path)
    finally:
        nightly.keep = nightly_keep
    assert "SITE MAY BE BROKEN" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()


def test_a_rollback_whose_upload_did_nothing_is_red(tmp_path, kept):
    w = front_off_green(tmp_path, kept)
    w.upload = lambda folder: None
    with pytest.raises(Red, match="not on the host as kept; the night that was up is back up"):
        nightly.rollback(w, kept, tmp_path / "alerts")
    assert nightly.Log(kept).up() == "2026-12-20" and b"2026-12-20" in w.host["2026-12-20/index.html"]


def test_rollback_first_proves_what_is_up(tmp_path, kept):
    w = front_off_green(tmp_path, kept)
    w.host = {"index.html": b"Coming soon."}; w.uploads.clear()
    with pytest.raises(Red, match="not a kept night"):
        nightly.rollback(w, kept, tmp_path / "alerts")
    assert w.uploads == []


def test_tidying_that_fails_after_green_keeps_the_night(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    real = nightly.prune
    nightly.prune = lambda *a: (_ for _ in ()).throw(OSError("Directory not empty"))
    try:
        row = go(w, kept, tmp_path)
    finally:
        nightly.prune = real
    assert row["result"] == "green" and row["tidy"] == "failed OSError" and w.uploads == ["canary", "front"]
    assert nightly.Log(kept).up() == "2026-12-20" and b"tonight" in w.host["index.html"]


def test_a_run_killed_during_its_upload_leaves_a_row_and_an_alert_and_blocks_the_next(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    real = w.upload

    def upload(folder):
        real(folder)
        raise KeyboardInterrupt  # stands in for SIGTERM: not an Exception
    w.upload = upload
    with pytest.raises(KeyboardInterrupt):
        go(w, kept, tmp_path)
    assert nightly.Log(kept).of("2026-12-20")[-1]["result"] == "uploading"
    assert "uploading" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()
    w.upload = real
    assert go(w, kept, tmp_path)["result"] == "blocked"


def test_tonights_page_already_up_means_what_is_up_is_unknown(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.host["2026-12-20/index.html"] = b"left over"
    assert "not the kept night" in go(w, kept, tmp_path)["why"] and w.uploads == []


def test_a_canary_with_nothing_new_is_not_uploaded(tmp_path, kept):
    # what is up already holds tonight's night folder and files (a night put up by hand before the job)
    w = World(tmp_path, front=False)
    tonight = site(tmp_path / "t", "2026-12-20", "tonight")
    both = tmp_path / "both"
    nightly.union(kept / "2026-12-19" / "site", tonight, "2026-12-20", both)
    nightly.keep(kept, "2026-12-19", both)
    up_now(w, kept)
    row = go(w, kept, tmp_path)
    assert row["result"] == "green" and row["uploaded"] is False and w.uploads == [] and row["up"] == "2026-12-19"


def test_a_broken_log_line_is_skipped_and_alerted(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    with (kept / "LOG.jsonl").open("a") as out:
        out.write('{"day": "2026-12-20", "resu')
    row = go(w, kept, tmp_path)
    assert row["result"] == "green" and row["log_broken"] == 1


def test_a_chosen_page_that_fails_its_walk_makes_way_for_the_usual_one_which_stays_off_the_site(tmp_path, kept):
    world = World(tmp_path)
    up_now(world, kept)
    world.choice, world.choice_breaks_the_walk = "taken", True
    row = go(world, kept, tmp_path)
    assert row["result"] == "held" and row["choice"] == "not taken: the walk" and len(world.builds) == 2 and not world.uploads
    world = World(tmp_path)
    world.walk_red, world.choice = True, None
    with pytest.raises(Red, match="walk"):
        nightly.made(world, "2026-12-20", None, tmp_path / "once")
    assert len(world.builds) == 1   # without a choice a failed walk is not tried again


@pytest.mark.parametrize("choice, why", [(None, "nobody chose this night's page"), ("not taken: no_room", "the chosen page was not taken: no_room")])
def test_a_page_that_nobody_chose_is_not_uploaded_and_a_choice_the_same_morning_puts_it_up(tmp_path, kept, choice, why):
    world = World(tmp_path)
    up_now(world, kept)
    world.choice, before = choice, dict(world.host)
    row = go(world, kept, tmp_path)
    assert (row["result"], row["why"]) == ("held", why) and "taken_down" not in row and nightly.Log(kept).of("2026-12-20")[-1]["result"] == "held"
    assert world.uploads == [] and world.host == before and not (kept / "2026-12-20").exists() and not list((tmp_path / "alerts").glob("*"))
    assert go(world, kept, tmp_path, upload=False)["result"] == "walked"   # a rehearsal still shows the usual page
    world.choice = "taken"
    assert go(world, kept, tmp_path)["result"] == "green" and nightly.Log(kept).up() == "2026-12-20"


def test_a_held_night_says_what_was_taken_down_and_is_still_on_the_site(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE)
    world.clock, world.choice, world.withdrawn, world.taken = MORNING, None, ["2026-12-18"], ["2026-12-01", "2026-12-17"]   # the 1st left the site long ago
    assert go(world, kept, tmp_path)["taken_down"] == ["2026-12-17", "2026-12-18"]
    world.taken_down = unreadable
    row = go(world, kept, tmp_path)
    assert row["result"] == "held" and "nobody can read" in row["taken_down"]


def test_a_night_built_again_without_its_piece_is_held_when_it_loses_the_chosen_page(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    world.clock, world.tonight_plays, build = MORNING, True, world.build

    def later(day, half, out, piece):
        world.withdrawn = ["2026-12-18", "2026-12-20"]   # the take-down arrives while the page with the piece is being built
        if not piece:
            world.choice = "not taken: too slow"
        return build(day, half, out, piece)

    world.build, uploads = later, len(world.uploads)
    row = go(world, kept, tmp_path)
    assert row["result"] == "held" and world.builds[-2:] == [True, False] and len(world.uploads) == uploads
    assert row["cleared"] == row["taken_down"] == ["2026-12-18"]   # out of the kept copy, still on the host


def test_a_held_night_says_so_too_when_an_earlier_run_only_cleared_the_kept_copy(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    world.clock, world.withdrawn, seen = MORNING, ["2026-12-18"], world.live_equals
    world.live_equals = lambda *words, **more: False   # the site is not as it was kept: red before any upload
    assert go(world, kept, tmp_path)["result"] == "red"
    world.live_equals, world.choice = seen, None
    row = go(world, kept, tmp_path)
    assert row["result"] == "held" and "cleared" not in row and row["taken_down"] == ["2026-12-18"]


def test_a_held_night_is_red_when_the_site_is_not_the_kept_one(tmp_path, kept):
    world = World(tmp_path)
    up_now(world, kept)
    world.choice, world.host = None, {}
    row = go(world, kept, tmp_path)
    assert row["result"] == "red" and "what is up is not the kept night" in row["why"] and world.uploads == []


def test_a_chosen_page_that_fails_only_with_its_piece_goes_up_without_it(tmp_path, kept):
    world, build = World(tmp_path), World.build
    up_now(world, kept)
    world.tonight_plays = True

    def choosy(day, half, out, piece):
        world.choice = "not taken: compose" if piece else "taken"
        return build(world, day, half, out, piece)

    world.build = choosy
    row = go(world, kept, tmp_path)
    assert row["result"] == "green" and world.builds == [True, False] and row["music"] == "left out: the chosen page with it was not taken: compose"


def test_a_rehearsal_is_red_when_the_host_tool_is_not_signed_in_and_says_that_the_page_is_right(tmp_path, kept):
    world = World(MORNING)
    world.signed = False
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts", upload=False)
    assert row["result"] == "red" and row["why"] == "the page is built and walked, but the host tool is not signed in" and world.uploads == []


STOPPED = {"day": "2026-12-20", "result": "red", "uploaded": True, "steps": [["way_back", "2026-12-19", False]]}


@pytest.mark.parametrize("end", [{"day": "2026-12-20", "result": "walked"}, STOPPED])
@pytest.mark.parametrize("spoiled", ["half", "one new file", "nobody can tell"])
def test_an_unfinished_upload_blocks_when_last_night_is_not_up_whole(tmp_path, kept, end, spoiled):
    w = World(tmp_path); up_now(w, kept)
    log = nightly.Log(kept)
    log.write({"day": "2026-12-20", "result": "uploading"})
    log.write(end)
    if spoiled == "half":
        w.host.pop("2026-12-19/plate.webp")
    elif spoiled == "one new file":
        w.host["2026-12-20/index.html"] = b"half new"
    else:
        w.live_equals = lambda *words, **more: (_ for _ in ()).throw(nightly.Unseen("no answer"))
    assert go(w, kept, tmp_path)["result"] == "blocked" and w.uploads == []


@pytest.mark.parametrize("end", [{"day": "2026-12-20", "result": "walked"}, STOPPED])
def test_an_unfinished_upload_is_settled_when_last_night_is_up_whole_and_the_night_goes_on(tmp_path, kept, end):
    w = World(tmp_path); up_now(w, kept)
    log = nightly.Log(kept)
    log.write({"day": "2026-12-20", "result": "uploading"})
    log.write(end)
    w.address = None
    w.store_photo_address = lambda day: None   # the first try after it stops before any upload, and doesn't have to look again
    assert go(w, kept, tmp_path)["result"] == "red" and [r["result"] for r in log.rows()][-2:] == ["still_up", "red"] and not nightly.unfinished(log.of("2026-12-20"))
    w.address = "https://images.unsplash.com/photo-1"
    row = go(w, kept, tmp_path)
    assert row["result"] == "green" and w.uploads == ["canary", "front"]


def test_a_rollback_by_hand_opens_the_way_for_a_night_that_was_up_and_wrong(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.break_upload = "drop:2026-12-20/plate.webp"
    nightly.Log(kept).write({"day": "2026-12-19", "result": "green", "up": "2026-12-19"})
    assert ("way_back", "2026-12-19", True) in go(w, kept, tmp_path)["steps"] and go(w, kept, tmp_path)["result"] == "blocked"
    assert nightly.rollback(w, kept, tmp_path / "alerts", "2026-12-19")["result"] == "rolled_back"   # its row is of the 19th
    w.uploads.clear()
    assert go(w, kept, tmp_path)["result"] == "blocked" and w.uploads == []   # a start by the clock doesn't undo what a person did
    assert go(w, kept, tmp_path, by_hand=True)["result"] == "green" and w.uploads == ["canary", "front"]
    assert go(w, kept, tmp_path)["result"] == "already_done"


@pytest.mark.parametrize("ends", ["the runner died", "the way back failed too", "nobody could check"])
@pytest.mark.parametrize("seen", [True, False])
def test_however_an_upload_ended_the_clock_doesnt_send_again_what_a_person_took_back(tmp_path, kept, ends, seen):
    w = World(tmp_path); up_now(w, kept)
    log = nightly.Log(kept)
    log.write({"day": "2026-12-19", "result": "green", "up": "2026-12-19"})
    look, blind = w.live_equals, lambda *words, **more: (_ for _ in ()).throw(nightly.Unseen("no answer"))
    if ends == "nobody could check":
        upload = w.upload
        w.upload = lambda folder: (upload(folder), setattr(w, "live_equals", blind))
        assert go(w, kept, tmp_path)["result"] == "unseen"
        w.upload = upload
    else:
        log.write({"day": "2026-12-20", "result": "uploading"})
        if ends == "the way back failed too":
            log.write({"day": "2026-12-20", "result": "red", "uploaded": True, "steps": [["way_back", "2026-12-19", False]]})
    w.live_equals = look if seen else blind   # blind: the rollback itself goes up and can't be checked
    assert nightly.rollback(w, kept, tmp_path / "alerts", "2026-12-19", force=True)["result"] == ("rolled_back" if seen else "unseen")
    w.live_equals = look
    w.uploads.clear()
    row = go(w, kept, tmp_path)
    assert row["result"] == "blocked" and "only a person" in row["why"] and w.uploads == []
    assert go(w, kept, tmp_path, by_hand=True)["result"] == "green"
    assert go(w, kept, tmp_path)["result"] == "already_done"


def test_a_rollback_that_no_person_asked_for_or_that_sent_this_very_night_holds_nothing_up(tmp_path, kept):
    log = nightly.Log(kept)
    log.write({"day": "2026-12-20", "result": "uploading"})
    log.write({"day": "2026-12-20", "result": "rolled_back", "up": "2026-12-19", "steps": ["looked again"]})
    log.write({"day": "2026-12-20", "result": "rolled_back", "up": "2026-12-20", "steps": ["rollback"]})
    log.write({"day": "2026-12-21", "result": "unseen", "uploaded": True, "steps": ["edition"]})   # the next night's own upload
    assert not nightly.taken_back(log, "2026-12-20") and not nightly.taken_back(log, "2026-12-21")


def never_sent(w, *, at):
    """The upload with this number stops before the host is asked to change the site."""
    real, count = w.upload, []

    def upload(folder):
        count.append(folder.name)
        if len(count) == at:
            raise nightly.Unsent("the upload ended with exit 1 after 261 s: upload_start, no_connection")
        real(folder)
    w.upload = upload
    return count


def test_an_upload_that_never_reached_the_site_leaves_last_night_alone_and_can_be_tried_again(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); before, count = dict(w.host), never_sent(w, at=1)
    row = go(w, kept, tmp_path)
    assert (row["result"], row["uploaded"]) == ("red", False) and "upload_start, no_connection" in row["why"] and "still up" in row["last_night"]
    assert w.host == before and count == ["canary"] and "BROKEN" not in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()
    assert go(w, kept, tmp_path)["result"] == "green"


def test_a_front_that_was_never_sent_still_brings_last_night_back_after_the_canary(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); before, count = dict(w.host), never_sent(w, at=2)
    row = go(w, kept, tmp_path)
    assert (row["result"], row["uploaded"], row["last_night"]) == ("red", True, "last night is back up") and w.host == before and count == ["canary", "front", "site"]


def test_an_upload_that_stopped_after_the_unpacking_began_brings_last_night_back(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); before, real, count = dict(w.host), w.upload, []

    def upload(folder):
        count.append(folder.name)
        real(folder)
        if len(count) == 1:
            raise Red("the upload ended with exit 1 after 40 s: unpack, http_504")
    w.upload = upload
    row = go(w, kept, tmp_path)
    assert (row["result"], row["uploaded"]) == ("red", True) and w.host == before and count == ["canary", "site"]


def test_a_machine_that_the_host_does_not_answer_uploads_nothing(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.checked_from = "Google Cloud"
    row = go(w, kept, tmp_path)
    assert (row["result"], row["uploaded"]) == ("red", False) and "no answer from the host" in row["why"] and w.uploads == []
    w.checked_from = "GitHub"   # the next run's machine
    assert go(w, kept, tmp_path)["result"] == "green"


def test_a_rehearsal_seals_nothing_and_stores_a_missing_photo_address(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.address = None
    row = go(w, kept, tmp_path, upload=False)
    assert row["result"] == "walked" and w.stored == 1 and w.uploads == [] and not hasattr(w, "sealed_at")


@pytest.mark.parametrize("upload", [True, False])
def test_with_the_address_switch_off_no_try_stores_one(tmp_path, kept, upload):
    w = World(tmp_path); up_now(w, kept); w.address = None
    def off(day):
        raise Red("the job may not write one")
    w.store_photo_address = off
    row = go(w, kept, tmp_path, upload=upload)
    assert row["result"] == "red" and "may not write one" in row["why"] and w.uploads == []


def test_the_way_back_never_puts_up_a_front_page_that_was_taken_down(tmp_path, kept):
    nightly.keep(kept, "2026-12-19", music_site(tmp_path / "last", "2026-12-19", False, "last"))   # its front page is the page of its night
    w = World(tmp_path)
    up_now(w, kept)
    w.taken = ["2026-12-19"]
    nightly.Log(kept).write({"day": "2026-12-20", "result": "uploading"})
    row = nightly.recover(w, kept, tmp_path / "alerts", "2026-12-20")
    assert row["steps"][-1] == ("way_back", "2026-12-19", False) and w.uploads == []


def test_a_forced_rollback_repairs_a_site_left_unknown(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    go(w, kept, tmp_path)
    w.host = {"index.html": b"half of something"}
    with pytest.raises(Red):
        nightly.rollback(w, kept, tmp_path / "alerts")
    row = nightly.rollback(w, kept, tmp_path / "alerts", force=True)
    assert row["result"] == "rolled_back" and w.host == nightly.files(kept / "2026-12-19" / "site")


def test_a_front_upload_never_drops_a_night_that_was_up(tmp_path, kept):
    w = World(tmp_path, front=False); up_now(w, kept)
    assert go(w, kept, tmp_path)["result"] == "green"           # 19 and 20 are up
    w.front = True
    row = nightly.night(w, kept, "2026-12-21", tmp_path / "alerts")
    assert row["result"] == "green" and w.uploads[-1] == "front"
    for night in ("2026-12-19", "2026-12-20", "2026-12-21"):
        assert f"{night}/index.html".encode() and w.host.get(f"{night}/index.html")
    assert b"2026-12-21" in w.host["index.html"]                  # the front is tonight's
    assert set(nightly.files(kept / "2026-12-21" / "site")) >= {"2026-12-19/index.html", "2026-12-20/index.html"}


def test_each_night_records_the_size_of_the_site(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    row = go(w, kept, tmp_path)
    assert row["site_files"] > 0 and row["site_bytes"] > 0 and "size_watch" not in row
    real = nightly.SIZE_WATCH
    nightly.SIZE_WATCH = 1
    try:
        row = nightly.night(w, kept, "2026-12-21", tmp_path / "alerts")
    finally:
        nightly.SIZE_WATCH = real
    assert row["result"] == "green" and "size_watch" in row


def test_after_a_stop_mid_upload_the_night_that_was_up_goes_back(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    nightly.Log(kept).write({"day": "2026-12-20", "result": "uploading"})
    w.host = {"index.html": b"half"}
    row = nightly.recover(w, kept, tmp_path / "alerts", "2026-12-20")
    assert row["result"] == "red" and ("way_back", "2026-12-19", True) in row["steps"]
    assert w.host == nightly.files(kept / "2026-12-19" / "site")
    assert "stopped during an upload" in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()
    w.uploads.clear()
    assert nightly.recover(w, kept, tmp_path / "alerts", "2026-12-20")["result"] == "nothing_to_recover" and w.uploads == []


def test_on_another_machine_the_recovery_still_asks_whether_the_new_page_is_gone(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    nightly.Log(kept).write({"day": "2026-12-20", "result": "uploading"})   # the folders of the run that was killed are not here
    asked, answers = [], w.live_equals
    w.live_equals = lambda folder, paths, absent=(), rounds=3: asked.extend(absent) or answers(folder, paths, absent, rounds)
    assert nightly.recover(w, kept, tmp_path / "alerts", "2026-12-20")["steps"][-1] == ("way_back", "2026-12-19", True)
    assert asked == ["2026-12-20/index.html"]


def test_a_push_failure_on_the_green_line_does_not_undo_the_night(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    calls = []

    def push(where):
        calls.append(1)
        if len(calls) >= 2:
            raise OSError("bucket")
    nightly.ON_WRITE = push
    try:
        row = go(w, kept, tmp_path)
    finally:
        nightly.ON_WRITE = None
    assert row["result"] == "green" and w.uploads == ["canary", "front"]


def test_seven_nights_are_kept_and_the_one_up_never_goes(tmp_path, kept):
    for n in range(20, 28):
        seed(kept, f"2026-12-{n}")
    assert nightly.prune(kept, "2026-12-19") == ["2026-12-20", "2026-12-21"]
    assert "2026-12-19" in [p.name for p in nightly.kept_nights(kept)]


def test_a_marked_file_with_other_bytes_is_refused(tmp_path, kept):
    tonight = site(tmp_path / "t", "2026-12-20", "tonight")
    clash = next(p for p in nightly.files(kept / "2026-12-19" / "site") if p.startswith("a/"))
    (tonight / clash).write_text("other")
    with pytest.raises(Red):
        nightly.union(kept / "2026-12-19" / "site", tonight, "2026-12-20", tmp_path / "u")


def test_only_what_a_visitor_can_ask_for_is_compared():
    assert nightly.served([".htaccess", ".hostinger/site.json", "index.html", "a/x.0123456789.css", "d/.secret"]) == ["index.html", "a/x.0123456789.css"]


def test_rollback_puts_the_night_before_the_one_up_back_and_the_next_night_starts_from_it(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    go(w, kept, tmp_path)
    row = nightly.rollback(w, kept, tmp_path / "alerts")
    assert row["result"] == "rolled_back" and row["day"] == "2026-12-19" and w.host == nightly.files(kept / "2026-12-19" / "site")
    assert nightly.Log(kept).up() == "2026-12-19"
    assert nightly.night(w, kept, "2026-12-21", tmp_path / "alerts")["result"] == "green"
    with pytest.raises(Red):
        nightly.rollback(w, kept, tmp_path / "alerts", "2026-11-01")


def test_no_rollback_between_half_past_two_and_the_edition(tmp_path, kept):
    w = World(tmp_path, clock=dt.datetime(2026, 12, 20, 3, 0, tzinfo=ET), edition=False); up_now(w, kept)
    seed(kept, "2026-12-18")
    with pytest.raises(Red, match="02:30"):
        nightly.rollback(w, kept, tmp_path / "alerts", "2026-12-18")
    assert w.uploads == [] and (tmp_path / "alerts" / "ALERT-2026-12-18.txt").exists()


# a start that cannot be saved, a rollback that is cut, nights that were taken down, the first copy


@pytest.fixture
def unsaved(monkeypatch):
    def fail(kept):
        raise OSError("the bucket did not answer")
    monkeypatch.setattr(nightly, "ON_WRITE", fail)


def test_nothing_is_uploaded_when_the_start_of_the_upload_cannot_be_saved(tmp_path, kept, unsaved):
    world = World(tmp_path)
    up_now(world, kept)
    row = go(world, kept, tmp_path)
    assert row["result"] == "red" and "could not be saved" in row["why"] and world.uploads == [] and row["uploaded"] is False
    with pytest.raises(Red, match="could not be saved"):
        nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19", force=True)
    assert world.uploads == []


def test_a_start_that_could_not_be_saved_does_not_hold_the_next_try(tmp_path, kept, monkeypatch):
    world = World(tmp_path)
    up_now(world, kept)
    saves = iter([OSError, None, None, None, None])
    def save(folder):
        if fault := next(saves, None):
            raise fault
    monkeypatch.setattr(nightly, "ON_WRITE", save)
    assert go(world, kept, tmp_path)["result"] == "red" and world.uploads == []
    assert go(world, kept, tmp_path)["result"] == "green"


@pytest.mark.parametrize("way", ["a failed night", "a stop"])
def test_the_way_back_leaves_out_a_night_that_was_taken_down(tmp_path, kept, way):
    seed(kept, "2026-12-18")
    shutil.copytree(kept / "2026-12-18/site/2026-12-18", kept / "2026-12-19/site/2026-12-18")
    (kept / "2026-12-19/SEAL").write_text(nightly.seal(kept / "2026-12-19/site"))
    world = World(tmp_path)
    up_now(world, kept)
    world.taken = ["2026-12-18"]
    if way == "a failed night":
        world.break_upload = "raise"
        assert go(world, kept, tmp_path)["steps"][-1] == ("way_back", "2026-12-19", True)
    else:
        nightly.Log(kept).write({"day": "2026-12-20", "result": "uploading"})
        assert nightly.recover(world, kept, tmp_path / "alerts", "2026-12-20")["steps"][-1] == ("way_back", "2026-12-19", True)
    assert not any(path.startswith("2026-12-18/") for path in world.host) and "2026-12-19/index.html" in world.host
    assert world.host == nightly.files(nightly.sealed(kept / "2026-12-19"))   # it is out of the kept copy too, so no later run needs the list


def test_a_list_of_take_downs_that_cannot_be_read_does_not_stop_the_way_back(tmp_path, kept):
    world = World(tmp_path)
    up_now(world, kept)
    nightly.Log(kept).write({"day": "2026-12-20", "result": "uploading"})
    def unread():
        raise Red("the list of take-downs cannot be read")
    world.away = unread
    assert nightly.recover(world, kept, tmp_path / "alerts", "2026-12-20")["steps"][-1] == ("way_back", "2026-12-19", True)


def test_a_rollback_that_is_cut_is_put_back_after_the_stop(tmp_path, kept):
    seed(kept, "2026-12-18")
    world = World(tmp_path)
    up_now(world, kept)
    nightly.Log(kept).write({"day": "2026-12-19", "result": "green", "up": "2026-12-19"})
    upload = world.upload
    def killed(folder):
        upload(folder)
        raise SystemExit
    world.upload = killed
    with pytest.raises(SystemExit):
        nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-18")
    world.upload = upload
    row = nightly.recover(world, kept, tmp_path / "alerts", "2026-12-20")
    assert row["steps"][-1] == ("way_back", "2026-12-19", True) and b"2026-12-19" in world.host["index.html"]


def test_a_forced_rollback_works_before_the_edition_too(tmp_path, kept):
    world = World(tmp_path, clock=dt.datetime(2026, 12, 20, 3, 0, tzinfo=ET), edition=False)
    assert nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19", force=True)["result"] == "rolled_back"


@pytest.mark.parametrize("on_the_host", [True, False])
def test_a_night_that_was_taken_down_goes_with_the_next_upload(tmp_path, kept, on_the_host):
    seed(kept, "2026-12-18")
    shutil.copytree(kept / "2026-12-18/site/2026-12-18", kept / "2026-12-19/site/2026-12-18")
    (kept / "2026-12-19/SEAL").write_text(nightly.seal(kept / "2026-12-19/site"))
    world = World(tmp_path)
    up_now(world, kept)
    if not on_the_host:   # somebody took it away by hand first
        world.host = {path: data for path, data in world.host.items() if not path.startswith("2026-12-18/")}
    world.taken = ["2026-12-18"]
    assert go(world, kept, tmp_path)["result"] == "green"
    assert not any(path.startswith("2026-12-18/") for path in world.host) and "2026-12-19/index.html" in world.host


def test_a_night_that_was_taken_down_never_goes_up_or_comes_back(tmp_path, kept):
    world = World(tmp_path)
    up_now(world, kept)
    world.taken = ["2026-12-20"]
    row = go(world, kept, tmp_path)
    assert row["result"] == "red" and "taken down" in row["why"]
    world.taken = ["2026-12-19"]
    with pytest.raises(Red, match="taken down"):
        nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19", force=True)
    assert world.uploads == []


def test_a_front_page_that_was_taken_down_needs_a_new_front(tmp_path, kept):
    page = kept / "2026-12-19/site/2026-12-19/index.html"
    (kept / "2026-12-19/site/index.html").write_bytes(page.read_bytes())
    (kept / "2026-12-19/SEAL").write_text(nightly.seal(kept / "2026-12-19/site"))
    world = World(tmp_path, front=False)
    up_now(world, kept)
    world.taken = ["2026-12-19"]
    row = go(world, kept, tmp_path)
    assert row["result"] == "red" and "SITE_FRONT is off" in row["why"] and world.uploads == []


def test_the_first_copy_is_kept_as_the_night_that_is_up_and_uploads_nothing(tmp_path):
    kept, world = tmp_path / "kept", World(tmp_path)
    world.host = nightly.files(site(tmp_path / "live", "2026-12-19", "last"))
    def first_copy(into):
        for path, data in world.host.items():
            (into / path).parent.mkdir(parents=True, exist_ok=True)
            (into / path).write_bytes(data)
        return ["2026-12-18", "2026-12-19"], ["2026-12-17"]
    world.first_copy, counted = first_copy, iter(["counted", "counted before"])
    world.first_count = lambda: next(counted)
    row = nightly.first(world, kept)
    assert row["up"] == "2026-12-19" and row["nights"] == ["2026-12-18", "2026-12-19"] and world.uploads == []
    assert row["not_on_the_site"] == ["2026-12-17"] and row["take_downs"] == "counted"
    with pytest.raises(Red, match="already"):
        nightly.first(world, kept)
    assert go(world, kept, tmp_path)["result"] == "green"


# nights with music and nights without it on one site


def mixed(tmp_path, *nights, makes_quiet=False):
    """A host and a bucket after these nights: (day, music) in order, each published by the core itself."""
    kept, row = tmp_path / "kept", None
    first, *rest = nights
    nightly.keep(kept, first[0], music_site(tmp_path / "first", first[0], first[1], "last"))
    world = World(tmp_path)
    world.makes_quiet = makes_quiet
    world.upload(kept / first[0] / "site")
    for day, music in rest:
        world.clock, world.tonight_plays = dt.datetime.fromisoformat(day + "T05:13:00-05:00"), music
        row = nightly.night(world, kept, day, tmp_path / "alerts")
        assert row["result"] == "green", row
    return world, kept, row


@pytest.mark.parametrize("front", [True, False])
@pytest.mark.parametrize("before, tonight", [(True, False), (False, True), (True, True)])
def test_every_player_on_the_site_may_play_and_is_credited_whatever_tonight_is(tmp_path, before, tonight, front):
    """The builder's rules forbid sound on a night without music: put up as they are, they would silence every older page with a piece."""
    kept = tmp_path / "kept"
    nightly.keep(kept, "2026-12-19", music_site(tmp_path / "s", "2026-12-19", before, "last"))
    world = World(tmp_path, front=front)
    world.upload(kept / "2026-12-19/site")
    world.tonight_plays = tonight
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["music"] == ("yes" if tonight else "quiet: none_fits"), row
    rules, listed, private = (world.host[path].decode() for path in SHARED)
    assert MUSIC_RULE in rules and "'none'; object-src" not in rules and "object-src 'none'" in rules
    for day, plays in (("2026-12-19", before), ("2026-12-20", tonight)):
        assert (f"{day}  Piece of {day}" in listed) is plays and listed.count(f"{day}  ") == plays
    assert listed.count("Music on this site") == 1 and listed.endswith("Photographs: Unsplash, credited on each page.\nTypefaces: SIL\n")
    assert "Jamendo" in private and "uncredited" not in row


def test_a_site_without_any_music_keeps_the_closed_rule(tmp_path):
    world, _, _ = mixed(tmp_path, ("2026-12-19", False), ("2026-12-20", False))
    assert "media-src 'none'" in world.host[".htaccess"].decode() and "Jamendo" not in world.host["LICENCES.txt"].decode()


def test_the_credits_of_all_nights_stay_through_quiet_ones_newest_first(tmp_path):
    world, _, row = mixed(tmp_path, ("2026-12-17", True), ("2026-12-18", False), ("2026-12-19", True), ("2026-12-20", False))
    listed = world.host["LICENCES.txt"].decode()
    assert [m[1] for m in nightly.CREDIT.finditer(listed)] == ["2026-12-19", "2026-12-17"] and "\n\n\n" not in listed


def test_an_older_page_that_the_list_never_named_is_said_and_does_not_stop_the_night(tmp_path):
    kept, old = tmp_path / "kept", music_site(tmp_path / "s", "2026-12-19", True, "last")
    (old / "LICENCES.txt").write_text("Photographs: Unsplash, credited on each page.\n")
    nightly.keep(kept, "2026-12-19", old)
    world = World(tmp_path)
    world.upload(kept / "2026-12-19/site")
    world.tonight_plays = False
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["uncredited"] == ["2026-12-19"]


@pytest.mark.parametrize("front", [True, False])
def test_a_kept_site_whose_own_files_forbid_its_music_is_mended_by_a_quiet_night(tmp_path, front):
    """What the job leaves when a quiet night's files replaced those of a night with a piece: the next quiet night must not stop on it."""
    kept, old = tmp_path / "kept", music_site(tmp_path / "s", "2026-12-19", True, "last")
    shutil.copyfile(music_site(tmp_path / "q", "2026-12-18", False) / ".htaccess", old / ".htaccess")
    shutil.copyfile(tmp_path / "q/privacy/index.html", old / "privacy/index.html")
    nightly.keep(kept, "2026-12-19", old)
    world = World(tmp_path, front=front)
    world.upload(kept / "2026-12-19/site")
    world.tonight_plays = False
    assert nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")["result"] == "green"
    assert MUSIC_RULE in world.host[".htaccess"].decode() and "Music · Jamendo" in world.host["privacy/index.html"].decode()


@pytest.mark.parametrize("step, why, builds", [   # a chosen page that fails its walk with the piece is first tried as the usual page, which keeps the piece
    ("build", "refused: the page is over the contract", [True, False]), ("hang", "TimeoutError", [True, False]),
    ("walk", "walk: a host outside the two named", [True, True, False])])
def test_a_piece_that_spoils_any_step_before_the_upload_is_left_out(tmp_path, step, why, builds):
    world, kept, _ = mixed(tmp_path, ("2026-12-19", False))
    world.clock, world.tonight_plays, world.spoils = MORNING, True, step
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["music"] == f"left out: {why}" and world.builds == builds
    assert nightly.playing(kept / "2026-12-20/site") == set()


def test_an_older_piece_that_was_taken_down_is_said_and_the_night_goes_up(tmp_path):
    world, kept, _ = mixed(tmp_path, ("2026-12-18", True), ("2026-12-19", False))
    world.clock, world.withdrawn = MORNING, ["2026-12-18"]
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["taken_down"] == ["2026-12-18"]


THREE = ("2026-12-17", False), ("2026-12-18", True), ("2026-12-19", False)


@pytest.mark.parametrize("front", [True, False])
def test_an_older_night_whose_piece_was_taken_down_gets_its_page_without_music(tmp_path, front):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    world.clock, world.front, world.withdrawn = MORNING, front, ["2026-12-18"]
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["cleared"] == ["2026-12-18"] and "taken_down" not in row
    assert world.host["2026-12-18/index.html"] == b"page 2026-12-18 tonight " and b"Piece of" not in world.host["LICENCES.txt"]
    assert world.host == nightly.files(kept / "2026-12-20/site")


def test_a_piece_is_taken_off_at_once_by_putting_up_the_same_night_again(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE[:2], makes_quiet=True)
    world.withdrawn = ["2026-12-18"]
    assert nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-18")["result"] == "rolled_back"
    assert world.host["index.html"] == world.host["2026-12-18/index.html"] == b"page 2026-12-18 tonight "
    assert world.host == nightly.files(nightly.sealed(kept / "2026-12-18"))   # the kept copy is the quiet one now
    world.clock, world.tonight_plays = MORNING, False
    assert nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")["result"] == "green"


def test_an_older_night_is_taken_off_at_once_the_same_way(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE)
    world.taken = ["2026-12-18"]
    row = nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19")
    assert row["result"] == "rolled_back" and row["cleared"] == ["2026-12-18"]
    assert not any(path.startswith("2026-12-18/") for path in world.host) and b"Piece of" not in world.host["LICENCES.txt"]
    assert not (nightly.sealed(kept / "2026-12-19") / "2026-12-18").exists()


def test_the_way_back_is_without_a_piece_that_was_taken_down_and_the_next_night_knows_it(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    world.clock, world.withdrawn, world.break_upload = MORNING, ["2026-12-18"], "raise"
    assert nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")["steps"][-1] == ("way_back", "2026-12-19", True)
    assert b"<audio" not in world.host["2026-12-18/index.html"]
    world.clock = MORNING + dt.timedelta(days=1)
    assert nightly.night(world, kept, "2026-12-21", tmp_path / "alerts")["result"] == "green"


def test_a_quiet_copy_that_is_not_as_it_was_sealed_is_not_used(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    (kept / "quiet/2026-12-18/site/2026-12-18/index.html").write_text("changed")
    world.clock, world.withdrawn = MORNING, ["2026-12-18"]
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["taken_down"] == ["2026-12-18"] and "cleared" not in row


def unreadable(site):
    raise Red("the list of take-downs has an entry that nobody can read")


@pytest.mark.parametrize("away", ["2026-12-17", "2026-12-19"])
@pytest.mark.parametrize("fault", ["raise", "drop:2026-12-20/plate.webp", "front"])
def test_a_night_taken_down_stays_away_when_the_upload_fails_and_the_music_cannot_be_judged(tmp_path, away, fault):
    """The second one is the front page's own night: the newest night left takes its place."""
    world, kept, _ = mixed(tmp_path, *THREE)
    world.clock, world.taken, world.taken_down = MORNING, [away], unreadable
    if fault == "front":
        world.check_front = lambda built, front: False
    else:
        world.break_upload = fault
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "red" and row["steps"][-1] == ("way_back", "2026-12-19", True)
    assert not any(path.startswith(away) for path in world.host)
    assert world.host["index.html"] == world.host["2026-12-18/index.html" if away == "2026-12-19" else "2026-12-19/index.html"]


@pytest.mark.parametrize("then", ["undone", "unreadable"])
def test_after_a_way_back_that_took_a_piece_off_the_next_night_does_not_need_the_same_list(tmp_path, then):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    world.clock, world.withdrawn, world.break_upload = MORNING, ["2026-12-18"], "raise"
    assert nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")["steps"][-1][-1] is True
    world.withdrawn, world.clock = [], MORNING + dt.timedelta(days=1)
    if then == "unreadable":
        world.taken_down = unreadable
    assert nightly.night(world, kept, "2026-12-21", tmp_path / "alerts")["result"] == "green"


@pytest.mark.parametrize("force", [False, True])
def test_a_piece_with_no_quiet_page_does_not_hold_back_another_take_down(tmp_path, force):
    world, kept, _ = mixed(tmp_path, ("2026-12-16", True), *THREE, makes_quiet=True)
    world.withdrawn, world.taken = ["2026-12-16"], ["2026-12-17"]
    row = nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19", force=force)
    assert row["result"] == "rolled_back" and row["cleared"] == ["2026-12-17"] and row["taken_down"] == ["2026-12-16"]
    assert not any(path.startswith("2026-12-17") for path in world.host)


def test_a_night_that_stays_the_front_page_for_days_can_be_taken_down(tmp_path):
    world, kept, _ = mixed(tmp_path, ("2026-12-17", False))
    world.front, world.tonight_plays = False, False
    world.clock = MORNING - dt.timedelta(days=2)
    assert nightly.night(world, kept, "2026-12-18", tmp_path / "alerts")["result"] == "green"
    world.taken, world.clock = ["2026-12-17"], world.clock.replace(hour=14)
    assert nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-18")["result"] == "rolled_back"
    assert world.host["index.html"] == b"page 2026-12-18 tonight " and not any(path.startswith("2026-12-17") for path in world.host)


def test_a_take_down_during_the_build_counts_for_the_same_night(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE)
    world.clock, build = MORNING, world.build
    def slow(*words):
        world.taken = ["2026-12-17"]
        return build(*words)
    world.build = slow
    assert nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")["cleared"] == ["2026-12-17"]
    assert not any(path.startswith("2026-12-17") for path in world.host)


@pytest.mark.parametrize("force", [False, True])
def test_a_rollback_is_red_when_the_night_it_leaves_still_answers(tmp_path, force):
    """Taken down first, so it is out of its own kept copy already; the host, or its cache, keeps the old page."""
    world, kept, _ = mixed(tmp_path, *THREE)
    world.taken, live_equals = ["2026-12-19"], world.live_equals
    world.live_equals = lambda folder, paths, absent=(), rounds=3: live_equals(folder, paths, absent, rounds) and "2026-12-19/index.html" not in absent
    with pytest.raises(Red, match="not on the host as kept"):
        nightly.rollback(world, kept, tmp_path / "alerts", force=force)


def test_a_copy_to_the_bucket_that_breaks_off_leaves_a_whole_night(tmp_path):
    kept = tmp_path / "kept"
    first = nightly.keep(kept, "2026-12-19", music_site(tmp_path / "s", "2026-12-19", False, "first"))
    before = (kept / "2026-12-19/SEAL").read_text()
    shutil.copytree(first, tmp_path / "first")
    later = nightly.keep(kept, "2026-12-19", music_site(tmp_path / "t", "2026-12-19", False, "later"), ["index.html"])
    assert nightly.sealed(kept / "2026-12-19") == later and nightly.loose(kept / "2026-12-19") == {"index.html"}
    assert sorted(path.name[:5] for path in (kept / "2026-12-19").iterdir()) == ["LOOSE", "SEAL", "site-"]
    shutil.copytree(tmp_path / "first", kept / "2026-12-19/site")   # the bucket has both sites, and the seal is the old one
    (kept / "2026-12-19/SEAL").write_text(before)
    assert nightly.sealed(kept / "2026-12-19") == kept / "2026-12-19/site" and not nightly.loose(kept / "2026-12-19")


def test_one_entry_that_nobody_can_read_does_not_hold_back_the_pieces_that_are_named(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    def in_part(site):
        raise nightly.Unread("the list of take-downs has an entry that nobody can read", [n for n in ["2026-12-18"] if n in nightly.playing(site)])
    world.clock, world.taken_down = MORNING, in_part
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["cleared"] == ["2026-12-18"] and "nobody can read" in row["taken_down"] and b"<audio" not in world.host["2026-12-18/index.html"]


def test_tonights_piece_taken_down_during_the_build_is_left_out(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    world.clock, world.tonight_plays, walk = MORNING, True, world.walk
    def slow(built):
        world.withdrawn = ["2026-12-20"]
        walk(built)
    world.walk = slow
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["music"] == "left out: taken down" and "taken_down" not in row
    assert "2026-12-20" not in nightly.playing(kept / "2026-12-20/site")


@pytest.mark.parametrize("nights", [None, []])   # not read at all, or with an entry that nobody can read
def test_tonights_piece_stays_out_when_the_list_cannot_be_read_any_more_after_the_build(tmp_path, nights):
    world, kept, _ = mixed(tmp_path, *THREE, makes_quiet=True)
    world.clock, world.tonight_plays, walk = MORNING, True, world.walk
    def unread(site):
        fault = Red("the list cannot be read")
        if nights is not None:
            fault.nights = nights
        raise fault
    def slow(built):
        world.taken_down = unread
        walk(built)
    world.walk = slow
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["music"] == "left out: nobody can say whether it was taken down"
    assert "2026-12-20" not in nightly.playing(kept / "2026-12-20/site")


def test_after_a_checked_upload_every_file_counts_again(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE)
    world.taken = ["2026-12-18"]
    nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19")
    world.host["LICENCES.txt"], world.clock, count = b"changed by somebody", MORNING, len(world.uploads)
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "red" and "not the kept night" in row["why"] and len(world.uploads) == count


def test_a_rollback_without_a_readable_list_uploads_nothing(tmp_path):
    world, kept, _ = mixed(tmp_path, *THREE)
    count, answers = len(world.uploads), iter([frozenset()])
    world.away = lambda: next(answers)   # it answers once and then no more
    with pytest.raises(Red):
        nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19")
    assert len(world.uploads) == count


def test_a_list_of_take_downs_that_cannot_be_read_does_not_stop_the_night(tmp_path, monkeypatch):
    world, kept, _ = mixed(tmp_path, ("2026-12-18", True), ("2026-12-19", False))
    def unread(site):
        raise Red("the list of take-downs cannot be read")
    world.clock, world.taken_down = MORNING, unread
    row = nightly.night(world, kept, "2026-12-20", tmp_path / "alerts")
    assert row["result"] == "green" and row["taken_down"] == "the list of take-downs cannot be read"


def test_a_rollback_never_brings_back_a_piece_that_was_taken_down(tmp_path):
    world, kept, _ = mixed(tmp_path, ("2026-12-18", True), ("2026-12-19", False), ("2026-12-20", False))
    world.clock, world.withdrawn, count = dt.datetime(2026, 12, 20, 14, 0, tzinfo=ET), ["2026-12-18"], len(world.uploads)
    with pytest.raises(Red, match="taken down"):
        nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19")
    assert len(world.uploads) == count
    world.withdrawn = []
    assert nightly.rollback(world, kept, tmp_path / "alerts", "2026-12-19")["result"] == "rolled_back"


# An upload that nobody could check

def unseen_after(w, uploads):
    """From this upload on, no place gets an answer from the site."""
    see = w.live_equals

    def look(folder, paths, absent=(), rounds=3):
        if len(w.uploads) >= uploads:
            raise nightly.Unseen("neither GitHub nor Google Cloud gets an answer from the site")
        return see(folder, paths, absent, rounds)
    w.live_equals = look
    return see


def next_day(w, kept, tmp_path):
    w.clock = MORNING + dt.timedelta(days=1)
    return nightly.night(w, kept, "2026-12-21", tmp_path / "alerts")


@pytest.mark.parametrize("uploads", [1, 2])
def test_an_upload_that_nobody_can_check_stays_and_nothing_more_goes_up(tmp_path, kept, uploads):
    w = World(tmp_path); up_now(w, kept); unseen_after(w, uploads)
    row = go(w, kept, tmp_path)
    assert row["result"] == "unseen" and w.uploads == ["canary", "front"][:uploads]
    assert "probably up" in row["why"] and nightly.files(nightly.sealed(kept / "2026-12-20")) == w.host
    assert "BROKEN" not in (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text() and nightly.Log(kept).up() is None


def test_when_nobody_can_see_what_is_up_nothing_is_uploaded(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); unseen_after(w, 0)
    row = go(w, kept, tmp_path)
    assert row["result"] == "red" and w.uploads == [] and not nightly.unfinished([row])


def test_the_next_night_finds_the_unchecked_page_right_and_goes_on(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see
    row = next_day(w, kept, tmp_path)
    assert row["result"] == "green" and row["settled"] == "2026-12-20 is up as made" and nightly.Log(kept).up() == "2026-12-21"
    assert b"2026-12-20" in w.host["2026-12-20/index.html"] and not (tmp_path / "alerts" / "ALERT-2026-12-20.txt").exists()


def test_the_next_night_puts_the_last_checked_night_back_when_the_page_is_wrong(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see; w.host.pop("2026-12-20/plate.webp")
    row = next_day(w, kept, tmp_path)
    assert row["result"] == "green" and "2026-12-19 is back up" in row["settled"] and w.uploads == ["canary", "front", "site", "canary", "front"]
    assert "2026-12-20/index.html" not in w.host and not (kept / "2026-12-20").exists()


def test_the_same_night_started_again_only_looks(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2); w.kind = "a drawing"
    go(w, kept, tmp_path); w.live_equals = see
    assert go(w, kept, tmp_path)["result"] == "recovered" and w.uploads == ["canary", "front"]
    assert go(w, kept, tmp_path)["result"] == "already_done"
    assert nightly.Log(kept).seen_before("2026-12-21", frozenset()) == ("2026-12-20", "a drawing")


def test_while_nobody_can_see_it_the_next_night_uploads_nothing(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path)
    assert next_day(w, kept, tmp_path)["result"] == "red" and w.uploads == ["canary", "front"]
    w.live_equals = see
    assert next_day(w, kept, tmp_path)["result"] == "green"


def test_a_rollback_that_nobody_can_check_uploads_once_and_the_next_night_goes_on(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); go(w, kept, tmp_path); w.uploads.clear(); see = unseen_after(w, 1)
    assert nightly.rollback(w, kept, tmp_path / "alerts")["result"] == "unseen" and w.uploads == ["site"]
    w.live_equals = see
    row = next_day(w, kept, tmp_path)
    assert row["result"] == "green" and row["settled"] == "2026-12-19 is up as made" and (kept / "2026-12-20").is_dir()


def test_a_wrong_rollback_that_nobody_could_check_never_costs_a_kept_night(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); go(w, kept, tmp_path); see = unseen_after(w, 3)
    nightly.rollback(w, kept, tmp_path / "alerts")
    w.live_equals = see; w.host.pop("index.html")
    assert "2026-12-20 is back up" in next_day(w, kept, tmp_path)["settled"] and (kept / "2026-12-19").is_dir()


@pytest.mark.parametrize("fault, result, words", [("raise", "red", "SITE MAY BE BROKEN"), ("drop:index.html", "red", "SITE MAY BE BROKEN"), ("blind", "unseen", "could not be checked")])
def test_a_way_back_of_the_next_night_that_fails_is_said_as_an_upload(tmp_path, kept, fault, result, words):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see; w.host.pop("2026-12-20/plate.webp")
    if fault == "blind":
        unseen_after(w, 3)
    else:
        w.break_upload = fault
    assert next_day(w, kept, tmp_path)["result"] == "red"
    upload = [row for row in nightly.Log(kept).rows() if row.get("uploaded")][-1]
    assert upload["result"] == result and words in upload["why"] and w.uploads == ["canary", "front", "site"]
    w.live_equals = see
    if fault == "blind":
        assert next_day(w, kept, tmp_path)["result"] == "green"


def test_a_canary_that_nobody_could_check_is_not_yet_the_nights_page(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 1)
    go(w, kept, tmp_path); w.live_equals = see
    row = go(w, kept, tmp_path)
    assert row["result"] == "green" and w.uploads == ["canary", "canary", "front"] and b"tonight" in w.host["index.html"]


def test_an_unchecked_night_that_is_taken_down_is_not_called_right(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see; w.taken = ["2026-12-20"]
    assert "taken down" in go(w, kept, tmp_path)["why"]
    nightly.rollback(w, kept, tmp_path / "alerts", "2026-12-20")
    assert "2026-12-20/index.html" not in w.host


def test_before_the_edition_an_unchecked_page_is_looked_at_and_nothing_goes_up(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see; w.host.pop("2026-12-20/plate.webp"); w.edition = False
    with pytest.raises(Red, match="between 02:30"):
        nightly.settled(w, kept, tmp_path / "alerts")
    assert w.uploads == ["canary", "front"]


def test_an_unchecked_page_is_not_right_while_a_file_of_the_night_before_still_answers(tmp_path, kept):
    old = "2026-12-19/plate.0123456789.webp"
    with_more = tmp_path / "more"
    nightly.keep_copy(nightly.sealed(kept / "2026-12-19"), with_more)
    (with_more / old).write_bytes(b"old")
    nightly.keep(kept, "2026-12-19", with_more)
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see
    tonight = nightly.sealed(kept / "2026-12-20")
    (tonight / old).unlink(); (kept / "2026-12-20/SEAL").write_text(nightly.seal(tonight))   # tonight's site without that file, and the host still has it
    assert old in w.host and "2026-12-19 is back up" in nightly.settled(w, kept, tmp_path / "alerts")


def test_a_way_back_of_the_next_night_takes_nothing_up_that_was_taken_down_and_can_be_found_after_a_stop(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see; w.host.pop("2026-12-20/plate.webp")
    cleared, clear = [], nightly.clear
    lines = []
    w.upload = lambda folder, up=w.upload: lines.append(nightly.Log(kept).rows()[-1]["result"]) or up(folder)
    try:
        nightly.clear = lambda world, where, name: cleared.append((name, len(lines))) or clear(world, where, name)
        nightly.settled(w, kept, tmp_path / "alerts")
    finally:
        nightly.clear = clear
    assert cleared[0] == ("2026-12-19", 0) and lines == ["uploading"]


def test_a_rollback_looks_first_at_an_upload_that_nobody_could_check(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); see = unseen_after(w, 2)
    go(w, kept, tmp_path); w.live_equals = see
    row = nightly.rollback(w, kept, tmp_path / "alerts")
    assert (row["result"], row["up"]) == ("rolled_back", "2026-12-19") and "recovered" in [r["result"] for r in nightly.Log(kept).rows()]


@pytest.mark.parametrize("sees_again, walked, result", [("GitHub", True, "green"), ("GitHub", False, "red"), ("GitHub", None, "unseen"), ("Google Cloud", None, "green")])
def test_the_front_needs_its_own_check_unless_only_the_second_place_sees_it(tmp_path, kept, sees_again, walked, result):
    w = World(tmp_path); up_now(w, kept); real = w.upload
    answers = iter([None, walked])
    w.check_front = lambda built, front: next(answers)

    def upload(folder):
        real(folder)
        w.checked_from = sees_again   # before the upload GitHub saw the site, else nothing would have been sent
    w.upload = upload
    row = go(w, kept, tmp_path)
    assert row["result"] == result and (row.get("rules") == "not checked") is (sees_again == "Google Cloud")
    assert result in ("red", "unseen") or row["checked_from"] == sees_again


def test_a_way_back_that_nobody_can_check_is_not_called_broken(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.break_upload = "drop:2026-12-20/plate.webp"; unseen_after(w, 2)
    assert go(w, kept, tmp_path)["result"] == "red"
    told = (tmp_path / "alerts" / "ALERT-2026-12-20.txt").read_text()
    assert "uploaded again and could not be checked" in told and "BROKEN" not in told


def test_a_night_that_was_up_and_taken_back_goes_up_again_only_when_a_person_starts_it(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    assert go(w, kept, tmp_path)["result"] == "green"
    assert nightly.rollback(w, kept, tmp_path / "alerts")["result"] == "rolled_back"
    w.uploads.clear()
    assert go(w, kept, tmp_path)["result"] == "already_done" and w.uploads == []   # the edition's late second start
    assert go(w, kept, tmp_path, by_hand=True)["result"] == "green" and w.uploads == ["canary", "front"]
    w.uploads.clear()
    assert go(w, kept, tmp_path, by_hand=True)["result"] == "already_done" and w.uploads == []


def icon(day: str) -> str:
    return f'<link rel="icon" type="image/png" sizes="64x64" href="/{day}/tab-64.0123456789.png">\n<link rel="apple-touch-icon" href="/{day}/tab-180.0123456789.png">\n'


SIGN = '<link rel="icon" type="image/svg+xml" href="/a/icon.0123456789.svg">\n'


def with_icons(root: Path, day: str, links: str) -> Path:
    """One night as the builder makes it, whose page, front page and privacy page name these icons."""
    music_site(root, day, True)
    for path in ("index.html", f"{day}/index.html", "privacy/index.html"):
        (root / path).write_text(links + (root / path).read_text())
    return root


@pytest.mark.parametrize("before, tonight", [(icon("2026-12-19"), icon("2026-12-20")), (SIGN, icon("2026-12-20")), (icon("2026-12-19"), SIGN)])
def test_the_privacy_page_has_the_icon_of_the_night_on_the_front_page(tmp_path, before, tonight):
    last, new = with_icons(tmp_path / "last", "2026-12-19", before), with_icons(tmp_path / "new", "2026-12-20", tonight)
    nightly.union(last, new, "2026-12-20", tmp_path / "first")   # tonight's page beside last night's front page
    nightly.carried(new, last, "2026-12-20", tmp_path / "then")
    for folder, shown in (("first", before), ("then", tonight)):
        page = (tmp_path / folder / "privacy/index.html").read_text()
        assert page.startswith(shown + "<ul") and page.count("<link") == shown.count("<link")


def test_a_privacy_page_from_before_it_had_the_night_s_icon_gets_it(tmp_path):
    last, new = (with_icons(tmp_path / day, day, icon(day)) for day in ("2026-12-19", "2026-12-20"))
    for side in (last, new):
        (side / "privacy/index.html").write_text(SIGN + _privacy_body(PRIVACY_LINES[True]))
    nightly.union(last, new, "2026-12-20", tmp_path / "first")
    nightly.carried(new, last, "2026-12-20", tmp_path / "then")
    assert [(tmp_path / folder / "privacy/index.html").read_text().split("<ul")[0] for folder in ("first", "then")] == [icon("2026-12-19"), icon("2026-12-20")]


def test_the_icon_of_a_night_that_was_taken_down_leaves_the_privacy_page_with_it(tmp_path):
    last, new = (with_icons(tmp_path / day, day, icon(day)) for day in ("2026-12-19", "2026-12-20"))
    nightly.carried(new, last, "2026-12-20", tmp_path / "both")
    left, changed = nightly.cleared(tmp_path / "kept", tmp_path / "both", tmp_path / "left", ["2026-12-20"], [])
    assert changed == ["2026-12-20"] and not (left / "2026-12-20").exists()
    assert (left / "privacy/index.html").read_text().startswith(icon("2026-12-19") + "<ul")
