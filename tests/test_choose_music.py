"""The night's entry: every reason, the files, the push, the limits. Fakes only; nothing is sent or paid for."""
from __future__ import annotations

import datetime
import io
import json
import logging
import re
import sys
import threading
import time
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pytest

from scripts import choose_music as cm
from src.sound import catalogue, jamendo, limits
from src.state_store import FirestoreStateStore, InMemoryStateStore
from tests.test_firestore_store import _RecordingFirestoreClient
from src.zeitgeist import evidence_archive, run_record
from src.zeitgeist.automatic_guard import request_digest
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_sound_choice import POSTS, reading, reply
from tests.test_sound_limits import FakeGuard, FakeLedger

DAY = "2026-12-19"
BY4 = "https://creativecommons.org/licenses/by/4.0/"
LINE = re.compile(r"soundtrack=[a-z_]+ calls=\d+ held=\d+\.\d{5} seconds=\d+")


def seed(store, day=DAY, posts=POSTS, word="Kiln", selected="c1", links=None):
    rid = run_record.make_run_id("daily_run", day, environ={})
    rows = [{"url_hash": f"h{n}", "title": post.split("\n")[0], "summary_clean": "\n".join(post.split("\n")[1:])}
            for n, post in enumerate(posts)]
    parts = {"intake_rows": rows, "groups": [{"cluster_id": "c1", "item_hashes": [r["url_hash"] for r in rows]}],
             "commissions": [{"pass": "published", "word": word, "selected_cluster_id": selected}],
             "published": [{"entry": {"word": word, "gloss": "A small light kept going"}}]}
    for doc_id, doc in evidence_archive.archive_documents(date_iso=day, run_id=rid, parts=parts):
        store.save_evidence_archive_doc(doc_id, doc)
    run_record.write_run_record(store, rid, {"kind": "daily_run", "date": day, "links": links,
                                             "written_at": datetime.datetime.now(datetime.timezone.utc).isoformat()})


class Bytes:
    def __init__(self):
        self.data = {}

    def put(self, key, blob):
        self.data[key] = blob

    def get(self, key):
        return self.data.get(key)

    def delete(self, key):
        self.data.pop(key, None)

    def keys(self):
        return list(self.data)


def embed(texts):
    out = []
    for text in texts:
        rng = np.random.default_rng(sum(map(ord, text)))
        out.append(rng.normal(size=8))
    return np.array(out)


def catalogue_store(day=DAY):
    tracks = [{"id": str(i), "title": f"Quiet Harbour {n}", "maker_id": str(100 + i), "seconds": 200, "licence_url": BY4}
              for n, i in enumerate(range(1, 7))]
    store = Bytes()
    catalogue.save(store, catalogue.build(tracks, embed, model="m", revision="r"), datetime.date.fromisoformat(day))
    return store


def live(track_id="1", **changes):
    base = {"id": track_id, "title": "Quiet Harbour 0", "maker_id": "101", "seconds": 200, "licence_url": BY4,
            "maker": "A Maker", "url": f"https://www.jamendo.com/track/{track_id}", "tags": {"ambient"}, "lang": "",
            "gender": "", "lyrics": False, "vocalinstrumental": "instrumental",
            "stream_url": f"https://prod-1.storage.jamendo.com/?trackid={track_id}&format=mp32&from=Ab%2Bc-d",
            "loudness": [10] * 120,
            "facts": {"speed": "low", "acoustic": "acoustic", "genres": ["driftgenre"], "instruments": ["cellofact"],
                      "moods": ["mournfulmood"]}}
    return {**base, **changes}


class FakeJamendo:
    def __init__(self, tracks=None, stream=True):
        self.tracks, self.stream = tracks, stream

    def live_track(self, track_id):
        if self.tracks is None:
            title = f"Quiet Harbour {int(track_id) - 1}"
            return live(track_id, title=title, maker_id=str(100 + int(track_id)))
        return self.tracks.get(track_id)

    def stream_ok(self, track_id):
        return self.stream


class LedgerGuard(FakeGuard):
    """Prices each call at its figure, reserves it at admission and settles it only when the call is answered.

    A call that raises leaves its reservation open, as the real guard does. clean=False settles over the hold.
    """

    def __init__(self, *prices, clean=True):
        super().__init__(*prices)
        self.ledger = FakeLedger({"reservations": {}, "providers": {"gemini": {"credit_baseline_usd": "0"}}})
        self.clean, self.open = clean, None

    def snapshot(self):
        return {"cash_exposure_usd": "0", "month": "2026-12"}

    def counted_genai_admission(self, operation, bounded, count_tokens, **audio):
        counted = super().counted_genai_admission(operation, bounded, count_tokens, **audio)
        digest = request_digest({"operation": operation, "request": bounded})
        self.open = self.ledger.document["reservations"][digest[:8]] = {
            "request_sha256": digest, "status": "reserved", "max_gross_usd": counted["maximum"]}
        return counted

    def call(self, provider, operation, maximum, send, expected_reference=None):
        reply = super().call(provider, operation, maximum, send, expected_reference)
        self.open.update(status="settled", actual_gross_usd="0.01" if self.clean else "9")
        return reply


class Raw:
    def __init__(self, *script):
        self.script = list(script)
        self.models = self
        self.count_tokens = None
        self.prompts = []

    def generate_content(self, **kwargs):
        self.prompts.append(kwargs["contents"])
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def good(named=(1,)):
    return [reply(reading()), reply({"titles": list(named)}), reply({"pick": 1, "why": "ok"})]


def deps_for(script=None, *, prices=("0.03", "0.03", "0.03"), clean=True, store=None, jam=None, day=DAY):
    raw = Raw(*(good() if script is None else script))
    made = SimpleNamespace(
        raw_client=raw, base_guard=LedgerGuard(*prices, clean=clean), catalogue_store=store or catalogue_store(day),
        embed=embed, model="m", revision="r", jamendo=jam or FakeJamendo(), clock=lambda: 0.0,
        candidate_store=Bytes())
    return made, (lambda: made)


class Pushed:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def __call__(self, root, paths, message):
        self.calls.append((list(paths), message))
        return self.ok


def night(tmp_path, store=None, **kwargs):
    store = store or InMemoryStateStore()
    if kwargs.pop("seeded", True):
        seed(store)
    made, factory = deps_for(**kwargs.pop("deps", {}))
    push = kwargs.pop("push", None) or Pushed()
    line = cm.run_night(DAY, store, factory, root=tmp_path, push=push, **kwargs)
    return line, store, made, push


def reason(line):
    return line.split()[0].split("=")[1]


def record(store):
    return store.load_run_record(cm.run_id(DAY))


def page_note(store):
    return (store.load_run_record(cm.page_note_id(DAY)) or {}).get("join")


def test_a_good_night_writes_two_files_pushes_them_and_logs_one_line(tmp_path):
    line, store, made, push = night(tmp_path)
    assert LINE.fullmatch(line) and reason(line) == "chosen" and " calls=3 held=0.09000 " in line
    assert push.calls == [(["data/soundtrack.json", "data/soundtrack_recording.json"], f"Add the music for {DAY}")]
    piece = json.loads((tmp_path / "data/soundtrack.json").read_text())
    assert (piece["word"], piece["credit"], piece["source"], piece["date"]) == ("Kiln", "by", "Jamendo", DAY)
    recording = json.loads((tmp_path / "data/soundtrack_recording.json").read_text())
    assert set(recording) == {"schema_version", "date", "url", "stream_url", "seconds", "loudness"}
    assert recording["url"] == piece["url"] and len(recording["loudness"]) == 120
    track_id = piece["url"].rsplit("/", 1)[1]
    assert recording["stream_url"] == f"https://prod-1.storage.jamendo.com/?trackid={track_id}&format=mp32&from=Ab%2Bc-d"
    assert record(store)["reason"] == "chosen" and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_the_record_is_saved_as_started_with_the_hold_before_each_call(tmp_path):
    store = InMemoryStateStore()
    seen = []
    made, factory = deps_for()
    original = made.raw_client.generate_content

    def spy(**kwargs):
        seen.append((record(store)["reason"], list(record(store)["held_usd"])))
        return original(**kwargs)

    made.raw_client.generate_content = spy
    seed(store)
    cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
    assert seen == [("started", ["0.03"]), ("started", ["0.03", "0.03"]), ("started", ["0.03", "0.03", "0.03"])]


def test_nothing_public_holds_post_text_a_reply_or_a_secret(tmp_path):
    line, store, made, push = night(tmp_path)
    text = " ".join(path.read_text() for path in tmp_path.rglob("*.json")) + line
    for forbidden in ("stayed lit", "Sale on lamps", "People are waiting", "It fits"):
        assert forbidden not in text.replace("Kiln", "")


def test_what_the_source_says_about_each_candidate_reaches_call_3_and_the_private_record_only(tmp_path):
    line, store, made, push = night(tmp_path)
    third = made.raw_client.prompts[2]
    assert "driftgenre" in third and "cellofact" in third and "mournfulmood" in third and '"speed": "low"' in third
    assert "driftgenre" not in made.raw_client.prompts[0] and "driftgenre" not in made.raw_client.prompts[1]
    private = record(store)
    assert private["living"] and private["candidates"][0]["facts"]["genres"] == ["driftgenre"]


def test_the_living_the_facts_and_the_reasons_never_reach_a_public_file_or_the_line(tmp_path):
    line, store, made, push = night(tmp_path)
    text = " ".join(path.read_text() for path in tmp_path.rglob("*")if path.is_file()) + line
    for private in ("waiting through the night", "driftgenre", "cellofact", "mournfulmood", "acoustic", "It fits", "ok"):
        assert private not in text.replace("soundtrack", "")


def test_a_null_pick_is_silence_no_file_no_push_and_the_reason_none_fits(tmp_path):
    script = [reply(reading()), reply({"titles": [1]}), reply({"pick": None, "why": "Too bright for the day."})]
    line, store, made, push = night(tmp_path, deps={"script": script})
    assert reason(line) == "none_fits" and push.calls == [] and not (tmp_path / "data").exists()
    private = record(store)
    assert private["pick_why"] == "Too bright for the day." and "track_id" not in private


def test_the_switch_is_off_by_default_and_nothing_happens(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cm.SWITCH, raising=False)
    monkeypatch.setattr(cm, "run_night", lambda *a, **k: pytest.fail("ran"))
    assert cm.main([]) == 0 and capsys.readouterr().out == ""
    monkeypatch.setenv(cm.SWITCH, "0")
    assert cm.main([]) == 0 and capsys.readouterr().out == ""


def test_with_the_switch_on_an_error_still_exits_0_with_one_line(monkeypatch, capsys):
    monkeypatch.setenv(cm.SWITCH, "1")
    monkeypatch.setattr("src.state_store.get_state_store", lambda repo_root: FirestoreStateStore(
        client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True))
    monkeypatch.setattr(cm, "run_night", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret text")))
    assert cm.main(["--date", DAY]) == 0
    out = capsys.readouterr().out
    assert out == "soundtrack=error calls=0 held=0.00000 seconds=0\n"


def test_a_bad_argument_still_exits_0_with_one_line(monkeypatch, capsys):
    monkeypatch.setenv(cm.SWITCH, "1")
    monkeypatch.setattr(cm, "run_night", lambda *a, **k: pytest.fail("ran"))
    assert cm.main(["--date"]) == 0 and cm.main(["--nope"]) == 0
    out = capsys.readouterr()
    assert out.out == "soundtrack=error calls=0 held=0.00000 seconds=0\n" * 2 and out.err == ""


def test_no_edition_in_this_run_is_logged_and_nothing_is_stored(tmp_path):
    line, store, made, push = night(tmp_path, seeded=False)
    assert reason(line) == "no_new_edition" and record(store) is None and push.calls == []


def test_a_second_start_makes_no_call_and_changes_nothing(tmp_path):
    line, store, made, push = night(tmp_path)
    before = record(store)
    made2, factory2 = deps_for()
    again = cm.run_night(DAY, store, factory2, root=tmp_path, push=push)
    assert reason(again) == "already_tried" and made2.raw_client.prompts == [] and record(store) == before


def test_the_edition_s_own_records_and_archive_are_not_changed(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    before = {k: json.dumps(v, sort_keys=True, default=str) for k, v in store._evidence_archive.items()}
    daily = json.dumps(store.load_run_records(kind="daily_run", limit=50), sort_keys=True, default=str)
    made, factory = deps_for()
    cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
    assert {k: json.dumps(v, sort_keys=True, default=str) for k, v in store._evidence_archive.items()} == before
    assert json.dumps(store.load_run_records(kind="daily_run", limit=50), sort_keys=True, default=str) == daily


@pytest.mark.parametrize("script,expected", [
    ([reply(reading(kind="none", posts=[], quotes=[]))], "nothing_unsaid"),
    ([reply(reading(quotes=["stayed lit", "made up"]))], "quote_not_found"),
    ([reply('{"kind": "fe', finish="MAX_TOKENS")], "reply_cut"),
    ([reply("nonsense")], "reply_unreadable"),
    ([reply(reading()), reply({"titles": []})], "no_title_fits"),
    ([reply(reading()), reply({"titles": [1]}), reply({"pick": None, "why": "no"})], "none_fits"),
    ([RuntimeError("down")], "call_failed"),
])
def test_each_model_failure_ends_the_night_without_files(tmp_path, script, expected):
    line, store, made, push = night(tmp_path, deps={"script": script})
    assert reason(line) == expected and record(store)["reason"] == expected
    assert push.calls == [] and not (tmp_path / "data").exists()


def test_a_guard_refusal_is_spend_refused(tmp_path):
    from src.zeitgeist.spend_guard import SpendBlocked
    line, store, made, push = night(tmp_path, deps={"script": [SpendBlocked("no")]})
    assert reason(line) == "spend_refused"


def test_a_call_above_its_limit_is_call_limit_and_nothing_is_sent(tmp_path):
    line, store, made, push = night(tmp_path, deps={"prices": ("0.06",)})
    assert reason(line) == "call_limit" and made.raw_client.prompts == [] and " calls=0 " in line


def history(store, day, holds, reason="chosen", **more):
    run_record.write_run_record(store, f"soundtrack:{day}", {"kind": "soundtrack", "date": day, "reason": reason,
                                "held_usd": holds, "written_at": f"{day}T05:00:00+00:00", **more})


def test_a_month_without_room_is_month_limit_and_nothing_is_sent(tmp_path):
    store = InMemoryStateStore()
    history(store, "2026-12-01", ["7.61"])
    line, store, made, push = night(tmp_path, store=store)
    assert reason(line) == "month_limit" and made.raw_client.prompts == []


def test_a_history_figure_that_cannot_be_read_is_record_unreadable(tmp_path):
    store = InMemoryStateStore()
    history(store, "2026-12-01", ["lots"])
    line, store, made, push = night(tmp_path, store=store)
    assert reason(line) == "record_unreadable" and made.raw_client.prompts == []


def test_archive_missing_when_the_posts_cannot_be_read(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "archive_missing" and made.raw_client.prompts == []


def test_a_missing_or_old_catalogue_stops_the_night(tmp_path):
    line, *_ = night(tmp_path, deps={"store": Bytes()})
    assert reason(line) == "catalogue_missing"
    old = catalogue_store("2026-11-01")
    line, *_ = night(tmp_path, store=InMemoryStateStore(), deps={"store": old})
    assert reason(line) == "catalogue_stale"


def test_a_track_that_fails_every_check_is_none_passed_checks(tmp_path):
    line, store, made, push = night(tmp_path, deps={"jam": FakeJamendo(stream=False)})
    assert reason(line) == "none_passed_checks" and " calls=2 " in line


def test_a_track_used_in_the_last_60_nights_is_not_offered_again(tmp_path):
    store = InMemoryStateStore()
    for n in range(1, 7):
        history(store, f"2026-12-{10 + n}", ["0.1"], track_id=str(n), maker_id=str(900 + n))
    line, *_ = night(tmp_path, store=store)
    assert reason(line) == "none_passed_checks"


def test_a_hold_that_did_not_settle_cleanly_means_no_piece_and_an_owner_note(tmp_path):
    line, store, made, push = night(tmp_path, deps={"clean": False})
    assert reason(line) == "ledger_not_clean" and push.calls == [] and record(store)["tell_owner"] is True
    assert not (tmp_path / "data").exists()


def test_a_night_that_ends_early_still_records_its_holds_so_the_month_can_be_counted(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "archive_missing" and record(store)["held_usd"] == []
    assert limits.month_room(store.load_run_records(kind="soundtrack", limit=50), "2026-12-20") == limits.MONTH_USD


def test_a_link_chosen_for_the_day_reads_the_posts_of_its_first_member_group(tmp_path):
    store = InMemoryStateStore()
    seed(store, selected="link_1", links=[{"link_id": "link_1", "member_ids": ["c1", "c9"]}])
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "chosen"


def test_a_link_the_record_does_not_list_is_archive_missing(tmp_path):
    store = InMemoryStateStore()
    seed(store, selected="link_1", links=[{"link_id": "link_2", "member_ids": ["c1"]}])
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "archive_missing"


def test_a_second_start_cannot_erase_a_finished_night_even_when_the_archive_cannot_be_read(tmp_path):
    line, store, made, push = night(tmp_path)
    before = record(store)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]
    made2, factory2 = deps_for()
    again = cm.run_night(DAY, store, factory2, root=tmp_path, push=push)
    assert reason(again) == "already_tried" and record(store) == before


def test_an_edition_whose_word_changed_during_the_choice_writes_nothing_and_ends_stale_edition(tmp_path):
    store = InMemoryStateStore()
    seed(store)

    class ChangingJamendo(FakeJamendo):
        def live_track(self, track_id):
            seed(store, word="Ember")
            return super().live_track(track_id)

    line, store, made, push = night(tmp_path, store=store, seeded=False, deps={"jam": ChangingJamendo()})
    assert reason(line) == "stale_edition" and record(store)["reason"] == "stale_edition"
    assert push.calls == [] and not (tmp_path / "data").exists()


def test_a_failed_push_is_publish_failed(tmp_path):
    line, store, made, push = night(tmp_path, push=Pushed(ok=False))
    assert reason(line) == "publish_failed" and record(store)["reason"] == "publish_failed"


def test_anything_else_is_error_with_the_class_name_only(tmp_path):
    store = InMemoryStateStore()
    seed(store)

    def broken():
        raise KeyError("secret detail")

    line = cm.run_night(DAY, store, broken, root=tmp_path, push=Pushed())
    assert reason(line) == "error" and record(store)["error_class"] == "KeyError"
    assert "secret" not in json.dumps(record(store))


def test_after_300_seconds_the_night_is_timeout_and_no_file_is_written(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    release = threading.Event()
    made, factory = deps_for()

    def stuck():
        release.wait(5)
        return made

    line = cm.run_night(DAY, store, stuck, root=tmp_path, push=Pushed(), total_seconds=0.2)
    release.set()
    assert reason(line) == "timeout" and record(store)["reason"] == "timeout" and not (tmp_path / "data").exists()


# the join


@pytest.fixture
def listening(monkeypatch):
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")


def with_join(tmp_path, answer, **kwargs):
    (tmp_path / "data/listen").mkdir(parents=True)
    for name in ("data/listen/2026-12-19.json", "data/plate-a.png", "data/plate-b.png"):
        (tmp_path / name).write_text("x")
    return night(tmp_path, join=answer, **kwargs)


def test_the_join_may_add_up_to_three_public_files_in_a_push_of_their_own(tmp_path, listening):
    names = ["data/listen/2026-12-19.json", "data/plate-a.png", "data/plate-b.png", "data/plate-c.png"]
    line, store, made, push = with_join(tmp_path, lambda day: names)
    assert reason(line) == "chosen" and [paths for paths, _ in push.calls] == [
        ["data/soundtrack.json", "data/soundtrack_recording.json"], names[:3]]
    assert [message for _, message in push.calls] == [f"Add the music for {DAY}", f"Add the listening page for {DAY}"]


@pytest.mark.parametrize("answer", [lambda d: "no_half", lambda d: None, lambda d: ["../secret", "/etc/passwd", "data/none.json"],
                                    lambda d: (_ for _ in ()).throw(RuntimeError("join down"))])
def test_a_join_that_gives_a_reason_or_fails_never_stops_the_two_files(tmp_path, answer, listening):
    line, store, made, push = with_join(tmp_path, answer)
    assert reason(line) == "chosen" and push.calls == [(["data/soundtrack.json", "data/soundtrack_recording.json"],
                                                        f"Add the music for {DAY}")]


def test_the_join_s_reason_is_kept_in_the_private_record(tmp_path, listening):
    line, store, made, push = with_join(tmp_path, lambda day: "no_half")
    assert page_note(store) == "no_half" and record(store)["reason"] == "chosen"


def test_a_page_push_that_fails_costs_the_page_only(tmp_path, listening):
    class FirstOnly(Pushed):
        def __call__(self, root, paths, message):
            super().__call__(root, paths, message)
            return len(self.calls) == 1

    line, store, made, push = with_join(tmp_path, lambda day: ["data/plate-a.png"], push=FirstOnly())
    assert reason(line) == "chosen" and record(store)["reason"] == "chosen" and page_note(store) == "1 files push_failed"


def test_a_join_that_hangs_is_cut_and_costs_the_page_only(tmp_path, monkeypatch, listening):
    release = threading.Event()
    monkeypatch.setattr(cm, "JOIN_SECONDS", 0.05)
    try:
        line, store, made, push = with_join(tmp_path, lambda day: release.wait(5) and ["data/plate-a.png"])
    finally:
        release.set()
    assert reason(line) == "chosen" and len(push.calls) == 1 and page_note(store) == "join_timeout"


# the page after every ending: the stored reason first, then the join, then the push of what it names


class Seen:
    """A join that notes what the store and the push held at the moment it was asked."""

    def __init__(self, store, push, files=()):
        self.store, self.push, self.files = store, push, list(files)
        self.asked, self.stored, self.pushes = [], "not asked", None

    def __call__(self, day):
        self.asked.append(day)
        stored = self.store.load_run_record(cm.run_id(DAY))
        self.stored = None if stored is None else stored["reason"]
        self.pushes = len(self.push.calls)
        return self.files


class ChangingJamendo(FakeJamendo):
    def __init__(self, store):
        super().__init__()
        self.edition_store = store

    def live_track(self, track_id):
        seed(self.edition_store, word="Ember")
        return super().live_track(track_id)


class DownJamendo(FakeJamendo):
    def live_track(self, track_id):
        raise jamendo.JamendoError("down")


def _plain(seeded=True, **deps):
    def make(tmp_path, store, join, push):
        if seeded:
            seed(store)
        return night(tmp_path, store=store, seeded=False, join=join, push=push, deps=dict(deps))[0]
    return make


def _before(setup, **deps):
    """A night that starts from a store that setup has changed."""
    def make(tmp_path, store, join, push):
        setup(store)
        return night(tmp_path, store=store, seeded=False, join=join, push=push, deps=dict(deps))[0]
    return make


def _without_first_part(store):
    seed(store)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]


def _with_history(*holds):
    def setup(store):
        seed(store)
        history(store, "2026-12-01", list(holds))
    return setup


def _taken_down(store):
    seed(store)
    withdrawn(store, DAY, "https://www.jamendo.com/track/9/x", "Someone")


def _jamendo_taken_down(store):
    seed(store)
    store.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})


def _stale(tmp_path, store, join, push):
    seed(store)
    return night(tmp_path, store=store, seeded=False, join=join, push=push, deps={"jam": ChangingJamendo(store)})[0]


def _model_files(tmp_path, store, join, push):
    seed(store)
    return cm.run_night(DAY, store, failing_model_files(), root=tmp_path, push=push, join=join)


def _error(tmp_path, store, join, push):
    seed(store)

    def broken():
        raise KeyError("secret detail")
    return cm.run_night(DAY, store, broken, root=tmp_path, push=push, join=join)


def _timeout(tmp_path, store, join, push):
    seed(store)
    release = threading.Event()
    made, factory = deps_for()

    def stuck():
        release.wait(5)
        return made
    line = cm.run_night(DAY, store, stuck, root=tmp_path, push=push, join=join, total_seconds=0.2)
    release.set()
    return line


def _tried_before(tmp_path, store, join, push):
    night(tmp_path, store=store)
    return cm.run_night(DAY, store, deps_for()[1], root=tmp_path, push=push, join=join)


# Each ending: what makes it, whether the page is asked for after it, and whether the music push succeeds.
ENDINGS = {
    "chosen": (_plain(), True, True),
    "publish_failed": (_plain(), False, False),
    "stale_edition": (_stale, True, True),
    "nothing_unsaid": (_plain(script=[reply(reading(kind="none", posts=[], quotes=[]))]), True, True),
    "quote_not_found": (_plain(script=[reply(reading(quotes=["stayed lit", "made up"]))]), True, True),
    "reply_cut": (_plain(script=[reply('{"kind": "fe', finish="MAX_TOKENS")]), True, True),
    "reply_unreadable": (_plain(script=[reply("nonsense")]), True, True),
    "no_title_fits": (_plain(script=[reply(reading()), reply({"titles": []})]), True, True),
    "none_fits": (_plain(script=[reply(reading()), reply({"titles": [1]}), reply({"pick": None, "why": "no"})]), True, True),
    "call_failed": (_plain(script=[RuntimeError("down")]), True, True),
    "spend_refused": (_plain(script=[SpendBlocked("no")]), True, True),
    "call_limit": (_plain(prices=("0.06",)), True, True),
    "month_limit": (_before(_with_history("7.61")), True, True),
    "record_unreadable": (_before(_with_history("lots")), True, True),
    "archive_missing": (_before(_without_first_part), True, True),
    "catalogue_missing": (_plain(store=Bytes()), True, True),
    "catalogue_stale": (_plain(store=catalogue_store("2026-11-01")), True, True),
    "none_passed_checks": (_plain(jam=FakeJamendo(stream=False)), True, True),
    "jamendo_unreachable": (_plain(jam=DownJamendo()), True, True),
    "ledger_not_clean": (_plain(clean=False), True, True),
    "model_files": (_model_files, True, True),
    "error": (_error, True, True),
    "timeout": (_timeout, True, True),
    "withdrawn": (_before(_taken_down), True, True),
    "source_withdrawn": (_before(_jamendo_taken_down), True, True),
    "no_new_edition": (_plain(seeded=False), False, True),
    "already_tried": (_tried_before, True, True),
}


def ended(tmp_path, name, switch="1", files=("data/plate-a.png",)):
    """Run the night that ends with this reason, with a join that notes what it saw. Returns the line, the store, the join
    and the push."""
    make, wanted, push_ok = ENDINGS[name]
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data/plate-a.png").write_text("x")
    store, push = InMemoryStateStore(), Pushed(ok=push_ok)
    join = Seen(store, push, files)
    return make(tmp_path, store, join, push), store, join, push


@pytest.mark.parametrize("name", list(ENDINGS))
def test_every_ending_stores_its_reason_and_then_asks_the_join_for_the_page_once(tmp_path, monkeypatch, name):
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    line, store, join, push = ended(tmp_path, name)
    assert reason(line) == name
    if not ENDINGS[name][1]:
        assert join.asked == [] and not any(m.startswith("Add the listening") for _, m in push.calls)
        return
    assert join.asked == [DAY]
    # A night with no record of its own (a take-down) has nothing stored, and the join reads what is there.
    assert join.stored == {"withdrawn": None, "source_withdrawn": None, "already_tried": "chosen"}.get(name, name)
    music = [(["data/soundtrack.json", "data/soundtrack_recording.json"], f"Add the music for {DAY}")] \
        if name == "chosen" else []
    assert join.pushes == len(music) and push.calls == music + [(["data/plate-a.png"], f"Add the listening page for {DAY}")]


@pytest.mark.parametrize("name", list(ENDINGS))
def test_with_the_listening_switch_off_no_ending_asks_the_join(tmp_path, monkeypatch, name):
    monkeypatch.delenv("ZEITGEIST_LISTEN_PAGE", raising=False)
    line, store, join, push = ended(tmp_path, name)
    assert reason(line) == name and join.asked == [] and not any(m.startswith("Add the listening") for _, m in push.calls)
    assert page_note(store) is None


@pytest.mark.parametrize("name", ["none_fits", "error", "timeout", "withdrawn"])
@pytest.mark.parametrize("trouble", ["raises", "hangs", "answers_a_reason"])
def test_a_join_that_fails_changes_neither_the_line_nor_the_stored_reason_on_any_ending(tmp_path, monkeypatch, name, trouble):
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    monkeypatch.setattr(cm, "JOIN_SECONDS", 0.05)
    release = threading.Event()
    make = ENDINGS[name][0]
    (tmp_path / "data").mkdir()
    store, push = InMemoryStateStore(), Pushed()
    answers = {"raises": lambda d: (_ for _ in ()).throw(RuntimeError("join down")),
               "hangs": lambda d: release.wait(5) and ["data/plate-a.png"], "answers_a_reason": lambda d: "no_half"}
    try:
        line = make(tmp_path, store, answers[trouble], push)
    finally:
        release.set()
    stored = record(store)
    assert reason(line) == name and (stored is None if name == "withdrawn" else stored["reason"] == name)
    assert push.calls == []


# the push


class Git:
    def __init__(self, answers, outputs=None):
        self.answers, self.outputs, self.commands = dict(answers), dict(outputs or {}), []

    def __call__(self, command, cwd, capture_output, timeout):
        self.commands.append(command[1:])
        key = command[1]
        value = self.answers.get(key, 0)
        code = value.pop(0) if isinstance(value, list) else value
        if isinstance(code, BaseException):
            raise code
        return SimpleNamespace(returncode=code, stdout=self.outputs.get(" ".join(command[1:]), b""))


def pushed(git, **kwargs):
    return cm.push_files(__import__("pathlib").Path("."), ["a", "b"], "msg", run=git, **kwargs)


def test_the_push_adds_commits_and_pushes_only_the_named_files():
    git = Git({"diff": 1})
    assert pushed(git) is True
    commands = [c for c in git.commands if c[0] in ("add", "commit", "push")]
    assert commands == [["add", "--", "a", "b"], ["commit", "-m", "msg", "--", "a", "b"], ["push"]]


def test_a_push_with_nothing_to_change_succeeds_without_a_commit():
    git = Git({"diff": 0})
    assert pushed(git) is True and not any(c[0] in ("commit", "push") for c in git.commands)


def test_a_rejected_push_is_rebased_and_tried_again_up_to_three_times():
    git = Git({"diff": 1, "push": [1, 1, 0]})
    assert pushed(git) is True and [c[0] for c in git.commands].count("pull") == 2
    git = Git({"diff": 1, "push": 1})
    assert pushed(git) is False and [c[0] for c in git.commands].count("push") == 3


REMOTE = {"rev-parse --abbrev-ref HEAD": b"main\n"}
FETCHED = [["fetch", "origin", "main"], ["merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD"]]


def test_a_push_that_timed_out_after_the_remote_took_it_is_not_a_failure():
    timeout = __import__("subprocess").TimeoutExpired("git", 60)
    git = Git({"diff": 1, "push": timeout, "merge-base": [0, 0]}, REMOTE)
    assert pushed(git) is True
    assert git.commands[-2:] == FETCHED


def test_a_late_answer_is_judged_by_whether_our_commit_is_in_the_remote_branch_even_when_it_has_moved_on():
    git = Git({"diff": 1, "push": 1, "pull": 1, "merge-base": [0, 0]}, REMOTE)
    assert pushed(git) is True and git.commands[-2:] == FETCHED


def test_a_push_that_failed_and_is_not_on_the_remote_is_a_failure():
    git = Git({"diff": 1, "push": 1, "merge-base": [0, 1]}, REMOTE)
    assert pushed(git) is False and git.commands[-2:] == FETCHED


def test_a_fetch_that_fails_is_not_proof_that_the_push_arrived():
    git = Git({"diff": 1, "push": 1, "fetch": 1}, REMOTE)
    assert pushed(git) is False


def test_an_earlier_commit_that_was_never_pushed_stops_the_push_before_the_commit():
    git = Git({"diff": 1, "merge-base": 1})
    assert pushed(git) is False and not any(c[0] in ("add", "commit", "push") for c in git.commands)
    assert ["merge-base", "--is-ancestor", "HEAD", "@{u}"] in git.commands


def test_a_rebase_that_fails_is_abandoned():
    git = Git({"diff": 1, "push": 1, "pull": 1})
    assert pushed(git) is False and ["rebase", "--abort"] in git.commands


def test_the_push_stops_at_its_time_limit():
    ticks = iter([0, 0, 100, 100, 100, 100])
    assert pushed(Git({"diff": 1}), clock=lambda: next(ticks), seconds=60) is False


def test_the_push_never_touches_the_edition_state():
    source = open(cm.__file__).read()
    assert "git_commit_and_push_with_retry" not in source.replace("not the edition's own push", "")


def test_after_a_timeout_the_output_stays_off_and_a_night_that_ended_in_time_turns_it_back_on(tmp_path, monkeypatch):
    shown = io.StringIO()
    monkeypatch.setattr(sys, "stdout", shown)
    release = threading.Event()
    made, factory = deps_for()

    def slow():
        release.wait(5)
        return made

    try:
        store = InMemoryStateStore()
        seed(store)
        cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
        assert sys.stdout is shown and logging.root.manager.disable == logging.NOTSET
        other = InMemoryStateStore()
        seed(other)
        assert reason(cm.run_night(DAY, other, slow, root=tmp_path, push=Pushed(), total_seconds=0.1)) == "timeout"
        assert sys.stdout is not shown and logging.root.manager.disable == logging.CRITICAL
    finally:
        release.set()
        logging.disable(logging.NOTSET)


def test_the_line_goes_to_the_stream_that_was_there_before_the_night_even_when_the_night_left_the_output_off(
        monkeypatch, capsys):
    monkeypatch.setenv(cm.SWITCH, "1")
    monkeypatch.setattr("src.state_store.get_state_store", lambda repo_root: FirestoreStateStore(
        client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True))

    def leaves_it_off(*args, **kwargs):
        sys.stdout = io.StringIO()
        return "soundtrack=timeout calls=0 held=0.00000 seconds=0"

    monkeypatch.setattr(cm, "run_night", leaves_it_off)
    shown = sys.stdout
    try:
        assert cm.main(["--date", DAY]) == 0
    finally:
        sys.stdout = shown
    assert capsys.readouterr().out == "soundtrack=timeout calls=0 held=0.00000 seconds=0\n"


def withdrawn(store, day, track, maker, kind="music_withdrawn"):
    store.save_run_record(f"withdrawn:{day}", {"kind": kind, "date": day, "track": track, "maker": maker,
                                               "at": f"{day}T09:00:00+00:00"})


def test_a_start_for_a_withdrawn_date_ends_as_withdrawn_before_any_call_and_stores_nothing(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    withdrawn(store, DAY, "https://www.jamendo.com/track/9/x", "Someone")
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "withdrawn" and " calls=0 " in line and made.raw_client.prompts == []
    assert record(store) is None and push.calls == []


def test_a_withdrawn_track_is_not_offered_again_on_any_other_night(tmp_path):
    store = InMemoryStateStore()
    for n in range(1, 7):
        withdrawn(store, f"2026-11-0{n}", f"https://www.jamendo.com/track/{n}/the-name", "Someone Else")
    line, store, made, push = night(tmp_path, store=store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_track_of_a_night_whose_whole_page_was_taken_down_is_not_offered_again(tmp_path):
    store = InMemoryStateStore()
    for n in range(1, 7):
        withdrawn(store, f"2026-11-0{n}", f"https://www.jamendo.com/track/{n}/the-name", "Someone Else", "page_withdrawn")
    line, store, made, push = night(tmp_path, store=store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_maker_of_a_night_whose_whole_page_was_taken_down_is_not_offered_again(tmp_path):
    store = InMemoryStateStore()
    withdrawn(store, "2026-11-01", "https://www.jamendo.com/track/99/x", "A Maker", "page_withdrawn")
    line, store, made, push = night(tmp_path, store=store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_withdrawn_maker_is_not_offered_again_whatever_the_case_of_the_name(tmp_path):
    store = InMemoryStateStore()
    withdrawn(store, "2026-11-01", "https://www.jamendo.com/track/99/x", " a MAKER ")
    line, store, made, push = night(tmp_path, store=store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_withdrawal_of_another_track_and_maker_changes_nothing(tmp_path):
    store = InMemoryStateStore()
    withdrawn(store, "2026-11-01", "https://www.jamendo.com/track/99/x", "Someone Else")
    line, *_ = night(tmp_path, store=store)
    assert reason(line) == "chosen"


def test_the_nightly_job_refuses_every_store_but_firestore_before_it_builds_anything(monkeypatch, capsys):
    monkeypatch.setenv(cm.SWITCH, "1")
    monkeypatch.setattr("src.state_store.get_state_store", lambda repo_root: InMemoryStateStore())
    monkeypatch.setattr(cm, "run_night", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))
    assert cm.main(["--date", DAY]) == 0
    assert capsys.readouterr().out.split()[0] == "soundtrack=wrong_store"


def test_while_all_jamendo_is_withdrawn_a_start_ends_as_source_withdrawn_before_any_call_and_stores_nothing(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    store.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "source_withdrawn" and " calls=0 " in line and made.raw_client.prompts == []
    assert record(store) is None and push.calls == []


def failing_model_files():
    from src.sound import choice

    def factory():
        raise choice.Stop("model_files")
    return factory


def test_a_night_whose_model_files_are_wrong_ends_its_record_as_model_files_with_no_call(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    line = cm.run_night(DAY, store, failing_model_files(), root=tmp_path, push=Pushed())
    assert reason(line) == "model_files" and " calls=0 " in line
    assert record(store)["reason"] == "model_files" and record(store)["held_usd"] == []


def test_a_second_start_after_model_files_is_allowed_and_a_second_start_after_another_end_is_not(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    cm.run_night(DAY, store, failing_model_files(), root=tmp_path, push=Pushed())
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "chosen" and record(store)["reason"] == "chosen"
    again, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(again) == "already_tried" and made.raw_client.prompts == []


class RacedStore(InMemoryStateStore):
    """Runs one other start in full right after the first read of the night's record: two starts that overlap."""

    def __init__(self, other):
        super().__init__()
        self.other, self.raced = other, False

    def load_run_record(self, run_id):
        found = super().load_run_record(run_id)
        if run_id == cm.run_id(DAY) and not self.raced:
            self.raced = True
            self.other(self)
        return found


def test_two_overlapping_starts_after_model_files_pay_for_one_night_only(tmp_path):
    first = {}

    def other(store):
        first["line"], _, first["made"], _ = night(tmp_path, store=store, seeded=False)

    store = RacedStore(other)
    store.raced = True
    seed(store)
    cm.run_night(DAY, store, failing_model_files(), root=tmp_path, push=Pushed())
    store.raced = False
    line, _, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(first["line"]) == "chosen" and len(first["made"].raw_client.prompts) == 3
    assert reason(line) == "already_tried" and made.raw_client.prompts == [] and push.calls == []
    assert record(store)["reason"] == "chosen" and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_a_night_is_paid_for_once_even_when_a_delete_of_its_record_is_sent_again_after_a_late_answer(tmp_path):
    paid = []

    class Late(InMemoryStateStore):
        """The client sends a delete again when the answer to it comes late: here, after another start has paid."""

        armed = True

        def delete_run_record(self, run_id):
            super().delete_run_record(run_id)
            if run_id == cm.run_id(DAY) and self.armed:
                self.armed = False
                made, factory = deps_for()
                line = cm.run_night(DAY, self, factory, root=tmp_path, push=Pushed())
                paid.append((reason(line), len(made.raw_client.prompts)))
                super().delete_run_record(run_id)

    store = Late()
    seed(store)
    cm.run_night(DAY, store, failing_model_files(), root=tmp_path, push=Pushed())
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
    paid.append((reason(line), len(made.raw_client.prompts)))
    assert sum(calls for _, calls in paid) == 3 and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_a_start_that_replaces_the_record_of_model_files_never_deletes_it(tmp_path):
    class NoDelete(InMemoryStateStore):
        def delete_run_record(self, run_id):
            raise AssertionError("deleted " + run_id)

    store = NoDelete()
    seed(store)
    cm.run_night(DAY, store, failing_model_files(), root=tmp_path, push=Pushed())
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "chosen" and record(store)["reason"] == "chosen"


def test_a_later_start_after_a_second_model_files_end_is_allowed_again(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    for _ in range(2):
        cm.run_night(DAY, store, failing_model_files(), root=tmp_path, push=Pushed())
    line, store, made, push = night(tmp_path, store=store, seeded=False)
    assert reason(line) == "chosen"


GOOD_LINE = "soundtrack=chosen calls=3 held=0.09000 seconds=1\n"


def main_with(monkeypatch, line=GOOD_LINE, rebuild=None, seconds=None, switch="1"):
    store = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    monkeypatch.setenv(cm.SWITCH, switch)
    monkeypatch.setattr("src.state_store.get_state_store", lambda repo_root: store)
    order = []

    def ran(day, st, make, **more):
        order.append("night")
        st.save_run_record(cm.run_id(day), {"reason": "chosen"})
        return line.strip()

    def rebuilt(st, today):
        order.append("rebuild")
        assert st.load_run_record(cm.run_id(DAY)) == {"reason": "chosen"}
        return rebuild() if rebuild else "rebuilt"

    monkeypatch.setattr(cm, "run_night", ran)
    monkeypatch.setattr(cm, "rebuild_catalogue", rebuilt)
    if seconds:
        monkeypatch.setattr(cm, "REBUILD_SECONDS", seconds)
        monkeypatch.setattr(cm, "MIN_REBUILD_SECONDS", 0.0)
    return store, order


class Out:
    """A stdout that keeps the order of its writes and flushes, to see what was out before something else began."""

    def __init__(self, events):
        self.events = events

    def write(self, text):
        self.events.append(("write", text))
        return len(text)

    def flush(self):
        self.events.append(("flush",))


def test_the_nights_line_is_flushed_before_the_rebuild_starts(monkeypatch):
    events = []
    store, order = main_with(monkeypatch, rebuild=lambda: events.append(("rebuild",)) or "rebuilt")
    monkeypatch.setattr(sys, "stdout", Out(events))
    assert cm.main(["--date", DAY]) == 0
    start = events.index(("rebuild",))
    assert ("write", GOOD_LINE.strip()) in events[:start] and ("flush",) in events[:start]
    assert events.index(("flush",)) > events.index(("write", GOOD_LINE.strip()))


def clock_of(began, after_the_night):
    """The job starts at began, as it is told, and the night ends at after_the_night."""
    seen = iter((began, began))
    return SimpleNamespace(monotonic=lambda: next(seen, after_the_night), time=lambda: 10_000.0)


def test_the_rebuild_gets_only_the_time_that_the_job_has_left(monkeypatch, capsys):
    store, order = main_with(monkeypatch)
    given = []
    monkeypatch.setattr(cm, "refresh_catalogue", lambda st, line, today, seconds: given.append(seconds) or "rebuilt")
    monkeypatch.setenv(cm.JOB_STARTED, "10000")
    monkeypatch.setattr(cm, "time", clock_of(1000.0, 1400.0))
    assert cm.main(["--date", DAY]) == 0
    assert given == [cm.JOB_SECONDS - cm.JOB_MARGIN_SECONDS - 400]


def test_a_night_that_used_the_job_s_time_leaves_no_rebuild(monkeypatch, capsys):
    store, order = main_with(monkeypatch)
    monkeypatch.setenv(cm.JOB_STARTED, "10000")
    monkeypatch.setattr(cm, "time", clock_of(1000.0, 1000.0 + cm.JOB_SECONDS - 10))
    assert cm.main(["--date", DAY]) == 0
    assert order == ["night"] and capsys.readouterr().out == GOOD_LINE + "catalogue=no_time\n"


def test_an_old_title_list_is_rebuilt_only_after_the_nights_result_is_stored(monkeypatch, capsys):
    store, order = main_with(monkeypatch)
    assert cm.main(["--date", DAY]) == 0
    assert order == ["night", "rebuild"]
    assert capsys.readouterr().out == GOOD_LINE + "catalogue=rebuilt\n"


def test_a_fresh_list_adds_no_line(monkeypatch, capsys):
    store, order = main_with(monkeypatch, rebuild=lambda: "fresh")
    assert cm.main(["--date", DAY]) == 0 and capsys.readouterr().out == GOOD_LINE


def test_a_rebuild_that_fails_leaves_the_night_its_line_and_its_exit_code(monkeypatch, capsys):
    def boom():
        raise RuntimeError("secret text")
    store, order = main_with(monkeypatch, rebuild=boom)
    assert cm.main(["--date", DAY]) == 0
    assert capsys.readouterr().out == GOOD_LINE + "catalogue=failed\n"
    assert store.load_run_record(cm.run_id(DAY)) == {"reason": "chosen"}


def test_a_rebuild_that_hangs_is_cut_by_its_own_time_limit_and_the_night_is_unchanged(monkeypatch, capsys):
    release = threading.Event()
    store, order = main_with(monkeypatch, rebuild=lambda: release.wait(5) and "rebuilt", seconds=0.05)
    try:
        assert cm.main(["--date", DAY]) == 0
    finally:
        release.set()
    assert capsys.readouterr().out == GOOD_LINE + "catalogue=timeout\n"
    assert store.load_run_record(cm.run_id(DAY)) == {"reason": "chosen"}


@pytest.mark.parametrize("word", ["error", "timeout", "wrong_store", "source_withdrawn"])
def test_no_rebuild_after_a_night_that_did_not_reach_its_record_or_after_the_source_was_withdrawn(monkeypatch, capsys, word):
    store, order = main_with(monkeypatch, line=f"soundtrack={word} calls=0 held=0.00000 seconds=0\n")
    assert cm.main(["--date", DAY]) == 0
    assert order == ["night"] and capsys.readouterr().out.count("catalogue=") == 0


def test_no_rebuild_with_the_switch_off(monkeypatch, capsys):
    store, order = main_with(monkeypatch, switch="0")
    assert cm.main(["--date", DAY]) == 0 and order == [] and capsys.readouterr().out == ""


# The job's time: every limit together ends 60 seconds before the job does, counted from the job's own start.


def slowest_push():
    """The seconds of a push whose answer never comes, where the remote answers each later question at the end of its limit."""
    clock = [0.0]

    def run(command, cwd, capture_output, timeout):
        if command[1] in ("push", "rev-parse", "fetch") or command[-1] == "FETCH_HEAD":
            clock[0] += timeout
        if command[1] == "push":
            raise __import__("subprocess").TimeoutExpired("git", timeout)
        return SimpleNamespace(returncode=1 if command[1] == "diff" else 0, stdout=b"main")

    cm.push_files(__import__("pathlib").Path("."), ["a"], "m", run=run, clock=lambda: clock[0])
    return clock[0]


def time_given(monkeypatch, started, now=10_000.0, switch="1"):
    """What main gives the night when the job's start is told like this; None when it starts no night."""
    main_with(monkeypatch)
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", switch)
    monkeypatch.delenv(cm.JOB_STARTED, raising=False)
    if started is not None:
        monkeypatch.setenv(cm.JOB_STARTED, started)
    given = []
    monkeypatch.setattr(cm, "run_night", lambda *a, total_seconds, **k: given.append(total_seconds) or GOOD_LINE.strip())
    monkeypatch.setattr(cm, "refresh_catalogue", lambda *a: None)
    monkeypatch.setattr(cm, "time", SimpleNamespace(monotonic=lambda: 50.0, time=lambda: now))
    assert cm.main(["--date", DAY]) == 0
    return given[0] if given else None


def test_a_push_with_its_check_of_the_remote_never_passes_its_two_limits():
    assert slowest_push() <= cm.PUSH_SECONDS + cm.REMOTE_CHECK_SECONDS


@pytest.mark.parametrize("age", [0, 45, 90])
def test_the_night_the_pushes_the_join_the_sweep_and_the_last_two_writes_end_a_minute_before_the_job(monkeypatch, age):
    night_seconds = time_given(monkeypatch, str(10_000.0 - age))
    assert 0 < night_seconds <= cm.TOTAL_SECONDS
    assert age + night_seconds + 2 * slowest_push() + cm.JOIN_SECONDS + slowest_push() + 2 * cm.WRITE_SECONDS <= 600 - 60


@pytest.mark.parametrize("switch,swept", [("1", 1), ("0", 0)])
def test_a_job_with_too_little_time_for_the_night_sweeps_first_and_starts_no_night(monkeypatch, capsys, switch, swept):
    asked = []
    monkeypatch.setattr(cm, "silence_pages", lambda root, store, push, left: asked.append((push, left())))
    given = time_given(monkeypatch, str(10_000.0 - 400), switch=switch)
    assert given is None and capsys.readouterr().out == "soundtrack=no_time calls=0 held=0.00000 seconds=0\n"
    assert len(asked) == swept and all(push is cm.sweep_files and 0 < left <= 140 for push, left in asked)


@pytest.mark.parametrize("told", [None, "", "soon", "nan", "inf", "10060"])
def test_a_start_that_is_not_told_or_cannot_be_true_counts_as_a_job_with_a_long_installation(monkeypatch, told):
    for switch in ("1", "0"):
        assert time_given(monkeypatch, told, switch=switch) == time_given(monkeypatch, str(10_000.0 - cm.SETUP_SECONDS), switch=switch)
    assert time_given(monkeypatch, told, switch="0") < cm.TOTAL_SECONDS


def test_with_the_listening_switch_on_and_no_start_told_the_rest_does_not_fit_and_no_night_is_started(monkeypatch, capsys):
    assert time_given(monkeypatch, None) is None
    assert capsys.readouterr().out == "soundtrack=no_time calls=0 held=0.00000 seconds=0\n"


@pytest.mark.parametrize("age", [600, 601, 3000, 10_000])
def test_a_job_that_is_told_to_be_as_old_as_its_limit_or_older_starts_no_night(monkeypatch, capsys, age):
    assert time_given(monkeypatch, str(10_000.0 - age), switch="0") is None
    assert capsys.readouterr().out == "soundtrack=no_time calls=0 held=0.00000 seconds=0\n"


class Hangs(InMemoryStateStore):
    """Keeps the run's records but never answers a save of the kind that is named, until released."""

    def __init__(self, hang):
        super().__init__()
        self.hang, self.release = hang, threading.Event()

    def save_run_record(self, run_id, record):
        if self.hang(record):
            self.release.wait(5)
        return super().save_run_record(run_id, record)


@pytest.mark.parametrize("what", ["the night's own record", "the note of the page"])
def test_the_last_two_writes_have_a_limit_and_a_write_that_hangs_costs_the_wait_only(tmp_path, monkeypatch, what):
    monkeypatch.setattr(cm, "WRITE_SECONDS", 0.2)
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    final = lambda record: "seconds_total" in record if what.startswith("the night") else record.get("kind") == cm.PAGE_NOTE_KIND
    store = Hangs(final)
    seed(store)
    began = time.monotonic()
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed(), join=lambda day: ["data/plate-a.png"])
    store.release.set()
    assert time.monotonic() - began < 3 and reason(line) == "chosen"


def test_a_job_with_too_little_time_left_starts_no_night_and_stores_nothing_so_a_later_job_can(monkeypatch, capsys):
    assert time_given(monkeypatch, str(10_000.0 - 400)) is None
    assert capsys.readouterr().out == "soundtrack=no_time calls=0 held=0.00000 seconds=0\n"


def test_the_rebuild_too_ends_a_minute_before_the_job_counted_from_its_start(monkeypatch):
    main_with(monkeypatch)
    given = []
    monkeypatch.setenv(cm.JOB_STARTED, "9910")
    monkeypatch.setattr(cm, "refresh_catalogue", lambda st, line, today, seconds: given.append(seconds))
    monkeypatch.setattr(cm, "time", SimpleNamespace(monotonic=lambda: 50.0, time=lambda: 10_000.0))
    assert cm.main(["--date", DAY]) == 0
    assert given == [600 - 60 - 90]


# A word that the public files would refuse is refused before the first paid call; names are compared in one form of the letters.


@pytest.mark.parametrize("word", ["Lantern ", " Lantern", "Lan" + chr(173) + "tern", "Lan" + chr(8203) + "tern"])
def test_a_word_with_an_outer_space_or_a_hidden_character_is_refused_before_any_call(tmp_path, word):
    store = InMemoryStateStore()
    seed(store, word=word)
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
    assert reason(line) == "not_public" and " calls=0 " in line and made.raw_client.prompts == []
    assert record(store)["reason"] == "not_public" and record(store)["held_usd"] == [] and not (tmp_path / cm.PIECE_PATH).exists()


def test_a_plain_word_is_still_chosen_for(tmp_path):
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    made, factory = deps_for()
    assert reason(cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())) == "chosen"


def test_a_makers_name_in_decomposed_letters_is_named_by_a_take_down_in_composed_letters(tmp_path):
    import unicodedata
    from src.sound import withdrawn as marks
    composed = "Zo" + chr(235) + " Maker"
    decomposed = unicodedata.normalize("NFD", composed)
    assert composed != decomposed
    for kept, offered in ((decomposed, composed), (composed, decomposed)):
        assert marks.names(marks.withdrawn_marks([{"track": None, "maker": kept}]), None, offered)


def test_a_chosen_night_reads_each_collection_once_for_each_look_it_takes(tmp_path):
    """The take-downs are read in four looks (before the calls, before publishing, in the join, in the sweep) and the night's
    edition twice (before the calls, before publishing); nothing is read in any other place."""
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    reads = []
    real = store.load_run_records
    store.load_run_records = lambda **kwargs: reads.append(kwargs.get("kind")) or real(**kwargs)
    made, factory = deps_for()
    cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
    assert reads.count("daily_run") == 2 and reads.count(cm.KIND) == 1
    assert reads.count("music_withdrawn") == reads.count("page_withdrawn") == 2 and len(reads) == 7
