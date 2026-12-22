"""The night's publish core against a host that is a dict: each upload replaces all of it. Fakes only."""
import datetime as dt
import fcntl
from pathlib import Path
import shutil

import pytest

from src.site_publish import nightly
from src.site_publish.nightly import Built, Red

ET = dt.timezone(dt.timedelta(hours=-5))
MORNING = dt.datetime(2026, 12, 20, 5, 13, tzinfo=ET)


def site(root: Path, day: str, word: str) -> Path:
    for path, text in {"index.html": f"front {day} {word}", ".htaccess": "rules", f"{day}/index.html": f"page {day} {word}",
                       f"{day}/plate.webp": f"plate {day}", f"a/style.{day.replace('-', '')[-10:].rjust(10, '0')}.css": "css " + day}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return root


class World:
    """The host is a dict: each upload replaces all of it, as hostinger up does. live_equals looks only at what a visitor can ask for, as the real one."""

    def __init__(self, tmp, clock=MORNING, edition=True, front=True):
        self.tmp, self.clock, self.edition, self.front = tmp, clock, edition, front
        self.host, self.uploads, self.signed, self.address, self.stored = {}, [], True, "https://images.unsplash.com/photo-1", 0
        self.half_red = self.build_red = self.walk_red = False
        self.break_upload = None   # "drop:<path>" loses a file on the next upload; "raise" fails the next upload halfway

    def now(self): return self.clock
    def edition_ready(self, day): return self.edition
    def signed_in(self): return self.signed
    def photo_address(self, day): return self.address
    def front_switch(self): return self.front
    def away(self): return frozenset(getattr(self, "taken", ()))
    def verify(self, built): pass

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

    def build(self, day, half, out):
        if self.build_red:
            raise Red("refused: the page is over the contract")
        return Built(site(out / "QUIET", day, "tonight"), "QUIET", "seal")

    def walk(self, built):
        if self.walk_red:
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

    def check_front(self, built):
        return self.live_equals(built.folder, None)


def seed(kept, day="2026-12-19"):
    nightly.keep(kept, day, site(kept.parent / ("src-" + day), day, "last"))


@pytest.fixture
def kept(tmp_path):
    k = tmp_path / "kept"
    seed(k)
    return k


def up_now(world, kept, day="2026-12-19"):
    world.host = nightly.files(kept / day / "site")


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


def test_an_unfinished_upload_blocks_even_after_a_later_rehearsal_row(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept)
    log = nightly.Log(kept)
    log.write({"day": "2026-12-20", "result": "uploading"})
    log.write({"day": "2026-12-20", "result": "walked"})
    assert go(w, kept, tmp_path)["result"] == "blocked" and w.uploads == []


def test_a_rehearsal_writes_nothing_to_the_store(tmp_path, kept):
    w = World(tmp_path); up_now(w, kept); w.address = None
    row = go(w, kept, tmp_path, upload=False)
    assert row["result"] == "red" and "rehearsal writes none" in row["why"] and w.stored == 0 and not hasattr(w, "sealed_at")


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
    assert row["result"] == "red" and "rollback comes first" in row["why"] and world.uploads == []


def test_the_first_copy_is_kept_as_the_night_that_is_up_and_uploads_nothing(tmp_path):
    kept, world = tmp_path / "kept", World(tmp_path)
    world.host = nightly.files(site(tmp_path / "live", "2026-12-19", "last"))
    def first_copy(into):
        for path, data in world.host.items():
            (into / path).parent.mkdir(parents=True, exist_ok=True)
            (into / path).write_bytes(data)
        return ["2026-12-18", "2026-12-19"]
    world.first_copy = first_copy
    assert nightly.first(world, kept)["up"] == "2026-12-19" and world.uploads == []
    with pytest.raises(Red, match="already"):
        nightly.first(world, kept)
    assert go(world, kept, tmp_path)["result"] == "green"
