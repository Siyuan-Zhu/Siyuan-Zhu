"""One upload at a time, wherever it runs: the note in the private bucket (src/site_publish/shared_lock.py)."""
import io
import json
import threading
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from src.site_publish import nightly
from src.site_publish.shared_lock import Held, SharedLock


class Shelf:
    """Google's bucket as far as the lock uses it: objects with a generation, and writes that hold only under a condition on it."""

    def __init__(self):
        self.objects, self.count, self.guard, self.lose, self.down = {}, 0, threading.Lock(), 0, False

    def open(self, request, timeout):
        address = urlsplit(request.full_url)
        asked = {key: values[0] for key, values in parse_qs(address.query).items()}
        assert request.get_header("Authorization") == "Bearer t" and timeout
        if self.down:
            raise urllib.error.URLError("down")
        with self.guard:
            body = self._answer(request, address.path, asked)
        if self.lose and request.get_method() == "POST":
            self.lose -= 1
            raise TimeoutError()   # written, and the answer is lost
        return io.BytesIO(body)

    def _answer(self, request, path, asked):
        def refuse(code):
            raise urllib.error.HTTPError("https://x", code, "", None, None)
        name = asked.get("name") or path.rsplit("/", 1)[1].replace("%2F", "/")
        held = self.objects.get(name)
        if (wanted := asked.get("ifGenerationMatch")) is not None and int(wanted) != (held[0] if held else 0):
            refuse(404 if request.get_method() == "DELETE" and not held else 412)
        if request.get_method() == "POST":
            self.count += 1
            self.objects[name] = (self.count, request.data)
            return json.dumps({"generation": str(self.count)}).encode()
        if not held or asked.get("generation") not in (None, str(held[0])):
            refuse(404)
        if request.get_method() == "DELETE":
            del self.objects[name]
            return b""
        return held[1] if asked.get("alt") == "media" else json.dumps({"generation": str(held[0])}).encode()


def lock(shelf, holder, now=lambda: 1000.0, seconds=60):
    return SharedLock("b", holder, seconds, token=lambda: "t", open_=shelf.open, clock=now, nap=lambda seconds: None)


def test_the_second_run_is_refused_until_the_first_gives_it_back():
    shelf = Shelf()
    first, second = lock(shelf, "github 1"), lock(shelf, "google 1")
    first.take()
    with pytest.raises(nightly.Red, match="another run holds the lock"):
        second.take()
    first.release()
    second.take()


def test_of_two_starts_at_once_one_wins_fifty_times():
    for _ in range(50):
        shelf, gate, won = Shelf(), threading.Barrier(2), []

        def start(holder):
            mine = lock(shelf, holder)
            gate.wait()
            try:
                mine.take()
                won.append(holder)
            except nightly.Red:
                pass
        runs = [threading.Thread(target=start, args=(holder,)) for holder in ("github 1", "google 1")]
        [run.start() for run in runs], [run.join() for run in runs]
        assert len(won) == 1


def test_an_ended_lock_is_taken_over_by_one_of_two_and_its_old_holder_cannot_delete_it():
    for _ in range(50):
        shelf, gate, won = Shelf(), threading.Barrier(2), []
        old = lock(shelf, "github 1")
        old.take()

        def start(holder):
            mine = lock(shelf, holder, now=lambda: 1061.0)
            gate.wait()
            try:
                mine.take()
                won.append(holder)
            except nightly.Red:
                pass
        runs = [threading.Thread(target=start, args=(holder,)) for holder in ("google 1", "google 2")]
        [run.start() for run in runs], [run.join() for run in runs]
        assert len(won) == 1
        old.release()
        with pytest.raises(nightly.Red, match="another run holds the lock"):
            lock(shelf, "google 3", now=lambda: 1062.0).take()


def test_it_holds_to_its_last_second():
    shelf = Shelf()
    lock(shelf, "github 1").take()
    with pytest.raises(nightly.Red):
        lock(shelf, "google 1", now=lambda: 1059.9).take()
    lock(shelf, "google 1", now=lambda: 1060.0).take()


def test_the_step_after_a_stop_gets_the_lock_of_its_own_killed_run_and_gives_it_back():
    shelf = Shelf()
    lock(shelf, "github 1").take()
    after = lock(shelf, "github 1", now=lambda: 1030.0)
    after.take()
    after.release()
    lock(shelf, "google 1").take()


def test_a_write_whose_answer_is_lost_is_still_ours():
    shelf = Shelf()
    shelf.lose = 1
    mine = lock(shelf, "github 1")
    mine.take()
    mine.release()
    assert not shelf.objects


def test_the_lock_of_a_run_that_is_known_to_be_dead_can_be_taken_and_no_other():
    shelf = Shelf()
    lock(shelf, "github 20300102085701 1").take()
    after = lock(shelf, "github 7 1")
    after.over = lambda holder: holder == "github 20300102085702 1"
    with pytest.raises(Held):
        after.take()
    after.over = lambda holder: holder == "github 20300102085701 1"
    after.take()
    with pytest.raises(Held):
        lock(shelf, "github 8 1").take()   # it is this run's now


def test_a_bucket_that_does_not_answer_gives_no_lock():
    shelf = Shelf()
    shelf.down = True
    with pytest.raises(nightly.Red, match="no answer from Google"):
        lock(shelf, "github 1").take()


def test_a_refusal_by_google_gives_no_lock_and_names_only_its_number():
    def refuse(request, timeout):
        raise urllib.error.HTTPError("https://x", 403, "the account's name", None, None)
    with pytest.raises(nightly.Red, match=r"^the lock could not be asked for: Google answers 403\Z"):
        SharedLock("b", "github 1", 60, token=lambda: "t", open_=refuse, nap=lambda seconds: None).take()


def test_a_note_that_cannot_be_read_is_nobodys_to_take():
    shelf = Shelf()
    shelf.objects["lock/site-publish"] = (1, b"{")
    with pytest.raises(nightly.Red, match="the lock cannot be read"):
        lock(shelf, "github 1").take()


def test_giving_it_back_never_stops_a_run(capsys):
    shelf = Shelf()
    mine = lock(shelf, "github 1")
    mine.release()   # never taken
    mine.take()
    shelf.down = True
    mine.release()
    assert "ends by itself" in capsys.readouterr().out
