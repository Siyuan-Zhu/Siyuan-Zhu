"""The night's entry: every reason, the stored result, the limits. Fakes only; nothing is sent or paid for."""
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
from src.sound import withdrawn as withdrawn_list
from src.sound.public_state import Report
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
    counted(store)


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

    def items(self):
        return dict(sorted(self.data.items()))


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
        return {"cash_exposure_usd": "0", "month": "2026-12", "cash_ceiling_usd": "30.00"}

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


class Receipts(LedgerGuard):
    """Settles every answered call at a tenth of its price, with its receipt. An admission and its call share a thread."""

    def __init__(self, *prices):
        super().__init__(*prices)
        self.mine = threading.local()

    def counted_genai_admission(self, operation, bounded, count_tokens, **audio):
        counted = super().counted_genai_admission(operation, bounded, count_tokens, **audio)
        self.mine.item = self.open
        return counted

    def call(self, provider, operation, maximum, send, expected_reference=None):
        reply = send()
        self.mine.item.update(status="settled", actual_gross_usd=str(Decimal(maximum) / 10), billing_reference="provider_usage_v1:x")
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


class Public:
    """The step that makes the public state right, as the night sees it: it notes the stored record of the night when it is asked."""

    def __init__(self, store, **report):
        self.store, self.report, self.asked = store, {"current": True, **report}, []

    def __call__(self):
        self.asked.append(record(self.store))
        return Report(**self.report)


def counted(store):
    """The store with its take-downs counted, as it is from the first day on."""
    withdrawn_list.first_count(store)
    return store


def night(store=None, **kwargs):
    store = counted(store or InMemoryStateStore())
    if kwargs.pop("seeded", True):
        seed(store)
    made, factory = deps_for(**kwargs.pop("deps", {}))
    line = cm.run_night(DAY, store, factory, **kwargs)
    return line, store, made


def reason(line):
    return line.split()[0].split("=")[1]


def record(store):
    return store.load_run_record(cm.run_id(DAY))


def page_note(store):
    return (store.load_run_record(cm.page_note_id(DAY)) or {}).get("public")


def piece_in(store):
    """The piece that the stored result offers to the public, or None."""
    return (record(store) or {}).get("piece")


def test_a_good_night_stores_its_piece_before_the_public_step_is_asked_and_gives_one_line():
    store = InMemoryStateStore()
    public = Public(store)
    line, store, made = night(store, public=public)
    assert LINE.fullmatch(line) and reason(line) == "chosen" and " calls=3 held=0.09000 " in line
    assert public.asked == [record(store)] and record(store)["reason"] == "chosen"
    piece, recording = record(store)["piece"], record(store)["recording"]
    assert (piece["word"], piece["credit"], piece["source"], piece["date"]) == ("Kiln", "by", "Jamendo", DAY)
    assert set(recording) == {"schema_version", "date", "url", "stream_url", "seconds", "loudness"}
    assert recording["url"] == piece["url"] and len(recording["loudness"]) == 120
    track_id = piece["url"].rsplit("/", 1)[1]
    assert recording["stream_url"] == f"https://prod-1.storage.jamendo.com/?trackid={track_id}&format=mp32&from=Ab%2Bc-d"
    assert record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_the_record_is_saved_as_started_with_the_hold_before_each_call():
    store = InMemoryStateStore()
    seen = []
    made, factory = deps_for()
    original = made.raw_client.generate_content

    def spy(**kwargs):
        seen.append((record(store)["reason"], list(record(store)["held_usd"])))
        return original(**kwargs)

    made.raw_client.generate_content = spy
    seed(store)
    cm.run_night(DAY, store, factory)
    assert seen == [("started", ["0.03"]), ("started", ["0.03", "0.03"]), ("started", ["0.03", "0.03", "0.03"])]


def test_nothing_public_holds_post_text_a_reply_or_a_secret():
    line, store, made = night()
    text = json.dumps([record(store)["piece"], record(store)["recording"]]) + line
    for forbidden in ("stayed lit", "Sale on lamps", "People are waiting", "It fits"):
        assert forbidden not in text.replace("Kiln", "")


def test_what_the_source_says_about_each_candidate_reaches_call_3_and_the_private_record_only():
    line, store, made = night()
    third = made.raw_client.prompts[2]
    assert "driftgenre" in third and "cellofact" in third and "mournfulmood" in third and '"speed": "low"' in third
    assert "driftgenre" not in made.raw_client.prompts[0] and "driftgenre" not in made.raw_client.prompts[1]
    private = record(store)
    assert private["living"] and private["candidates"][0]["facts"]["genres"] == ["driftgenre"]


def test_the_living_the_facts_and_the_reasons_never_reach_a_public_file_or_the_line():
    line, store, made = night()
    text = json.dumps([record(store)["piece"], record(store)["recording"]]) + line
    for private in ("waiting through the night", "driftgenre", "cellofact", "mournfulmood", "acoustic", "It fits", "ok"):
        assert private not in text.replace("soundtrack", "")


def test_a_null_pick_is_silence_no_file_no_push_and_the_reason_none_fits():
    script = [reply(reading()), reply({"titles": [1]}), reply({"pick": None, "why": "Too bright for the day."})]
    line, store, made = night(deps={"script": script})
    assert reason(line) == "none_fits" and piece_in(store) is None
    private = record(store)
    assert private["pick_why"] == "Too bright for the day." and "track_id" not in private


def test_the_switch_is_off_by_default_and_nothing_happens(monkeypatch, capsys):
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


def test_no_edition_in_this_run_is_logged_and_nothing_is_stored():
    line, store, made = night(seeded=False)
    assert reason(line) == "no_new_edition" and record(store) is None


def test_a_second_start_makes_no_call_and_changes_nothing():
    line, store, made = night()
    before = record(store)
    made2, factory2 = deps_for()
    again = cm.run_night(DAY, store, factory2)
    assert reason(again) == "already_tried" and made2.raw_client.prompts == [] and record(store) == before


def test_the_edition_s_own_records_and_archive_are_not_changed():
    store = InMemoryStateStore()
    seed(store)
    before = {k: json.dumps(v, sort_keys=True, default=str) for k, v in store._evidence_archive.items()}
    daily = json.dumps(store.load_run_records(kind="daily_run", limit=50), sort_keys=True, default=str)
    made, factory = deps_for()
    cm.run_night(DAY, store, factory)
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
def test_each_model_failure_ends_the_night_without_files(script, expected):
    line, store, made = night(deps={"script": script})
    assert reason(line) == expected and record(store)["reason"] == expected
    assert piece_in(store) is None


def test_a_guard_refusal_is_spend_refused():
    from src.zeitgeist.spend_guard import SpendBlocked
    line, store, made = night(deps={"script": [SpendBlocked("no")]})
    assert reason(line) == "spend_refused"


def test_a_call_above_its_limit_is_call_limit_and_nothing_is_sent():
    line, store, made = night(deps={"prices": ("0.06",)})
    assert reason(line) == "call_limit" and made.raw_client.prompts == [] and " calls=0 " in line


def history(store, day, holds, reason="chosen", **more):
    run_record.write_run_record(store, f"soundtrack:{day}", {"kind": "soundtrack", "date": day, "reason": reason,
                                "held_usd": holds, "written_at": f"{day}T05:00:00+00:00", **more})


def test_a_month_without_room_is_month_limit_and_nothing_is_sent():
    store = InMemoryStateStore()
    history(store, "2026-12-01", ["7.61"])
    line, store, made = night(store)
    assert reason(line) == "month_limit" and made.raw_client.prompts == []


def test_a_history_figure_that_cannot_be_read_is_record_unreadable():
    store = InMemoryStateStore()
    history(store, "2026-12-01", ["lots"])
    line, store, made = night(store)
    assert reason(line) == "record_unreadable" and made.raw_client.prompts == []


def test_archive_missing_when_the_posts_cannot_be_read():
    store = InMemoryStateStore()
    seed(store)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]
    line, store, made = night(store, seeded=False)
    assert reason(line) == "archive_missing" and made.raw_client.prompts == []


def test_a_missing_or_old_catalogue_stops_the_night():
    line, *_ = night(deps={"store": Bytes()})
    assert reason(line) == "catalogue_missing"
    old = catalogue_store("2026-11-01")
    line, *_ = night(deps={"store": old})
    assert reason(line) == "catalogue_stale"


def test_a_track_that_fails_every_check_is_none_passed_checks():
    line, store, made = night(deps={"jam": FakeJamendo(stream=False)})
    assert reason(line) == "none_passed_checks" and " calls=2 " in line


def test_a_track_used_in_the_last_60_nights_is_not_offered_again():
    store = InMemoryStateStore()
    for n in range(1, 7):
        history(store, f"2026-12-{10 + n}", ["0.1"], track_id=str(n), maker_id=str(900 + n))
    line, *_ = night(store)
    assert reason(line) == "none_passed_checks"


def test_a_hold_that_did_not_settle_cleanly_means_no_piece_and_an_owner_note():
    line, store, made = night(deps={"clean": False})
    assert reason(line) == "ledger_not_clean" and record(store)["tell_owner"] is True
    assert piece_in(store) is None


def test_a_night_that_ends_early_still_records_its_holds_so_the_month_can_be_counted():
    store = InMemoryStateStore()
    seed(store)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]
    line, store, made = night(store, seeded=False)
    assert reason(line) == "archive_missing" and record(store)["held_usd"] == []
    assert limits.month_room(store.load_run_records(kind="soundtrack", limit=50), "2026-12-20") == limits.MONTH_USD


def test_a_link_chosen_for_the_day_reads_the_posts_of_its_first_member_group():
    store = InMemoryStateStore()
    seed(store, selected="link_1", links=[{"link_id": "link_1", "member_ids": ["c1", "c9"]}])
    line, store, made = night(store, seeded=False)
    assert reason(line) == "chosen"


def test_a_link_the_record_does_not_list_is_archive_missing():
    store = InMemoryStateStore()
    seed(store, selected="link_1", links=[{"link_id": "link_2", "member_ids": ["c1"]}])
    line, store, made = night(store, seeded=False)
    assert reason(line) == "archive_missing"


def test_a_second_start_cannot_erase_a_finished_night_even_when_the_archive_cannot_be_read():
    line, store, made = night()
    before = record(store)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]
    made2, factory2 = deps_for()
    again = cm.run_night(DAY, store, factory2)
    assert reason(again) == "already_tried" and record(store) == before


def test_an_edition_whose_word_changed_during_the_choice_writes_nothing_and_ends_stale_edition():
    store = InMemoryStateStore()
    seed(store)

    class ChangingJamendo(FakeJamendo):
        def live_track(self, track_id):
            seed(store, word="Ember")
            return super().live_track(track_id)

    line, store, made = night(store, seeded=False, deps={"jam": ChangingJamendo()})
    assert reason(line) == "stale_edition" and record(store)["reason"] == "stale_edition"
    assert piece_in(store) is None


def test_a_piece_that_did_not_go_out_is_publish_failed_on_the_line_and_stays_chosen_in_the_store():
    store = InMemoryStateStore()
    line, store, made = night(store, public=Public(store, current=False, trouble={"push_failed"}))
    assert reason(line) == "publish_failed" and record(store)["reason"] == "chosen" and piece_in(store)


def test_anything_else_is_error_with_the_class_name_only():
    store = InMemoryStateStore()
    seed(store)

    def broken():
        raise KeyError("secret detail")

    line = cm.run_night(DAY, store, broken)
    assert reason(line) == "error" and record(store)["error_class"] == "KeyError"
    assert "secret" not in json.dumps(record(store))


def test_after_300_seconds_the_night_is_timeout_and_no_file_is_written():
    store = InMemoryStateStore()
    seed(store)
    release = threading.Event()
    made, factory = deps_for()

    def stuck():
        release.wait(5)
        return made

    line = cm.run_night(DAY, store, stuck, total_seconds=0.2)
    release.set()
    assert reason(line) == "timeout" and record(store)["reason"] == "timeout" and piece_in(store) is None


# the public step


@pytest.mark.parametrize("step", ["raises", "hangs"])
def test_a_public_step_that_fails_or_hangs_costs_neither_the_result_nor_the_night(step):
    release = threading.Event()
    answers = {"raises": lambda: (_ for _ in ()).throw(RuntimeError("private text")), "hangs": lambda: release.wait(5)}
    try:
        line, store, made = night(public=answers[step], public_seconds=0.05)
    finally:
        release.set()
    assert reason(line) == "publish_failed" and record(store)["reason"] == "chosen" and piece_in(store)
    assert "private text" not in json.dumps(store.load_run_record(cm.page_note_id(DAY)))


@pytest.mark.parametrize("name", ["none_fits", "error", "timeout", "withdrawn"])
@pytest.mark.parametrize("step", ["raises", "hangs", "has trouble"])
def test_a_public_step_that_fails_changes_neither_the_line_nor_the_stored_reason_on_any_ending(monkeypatch, name, step):
    monkeypatch.setitem(cm.run_night.__kwdefaults__, "public_seconds", 0.05)
    release, store, asked = threading.Event(), counted(InMemoryStateStore()), []
    answers = {"raises": lambda: (_ for _ in ()).throw(RuntimeError("private text")), "hangs": lambda: release.wait(5),
               "has trouble": lambda: Report(trouble={"push_failed"})}
    try:
        line = ENDINGS[name][0](store, lambda: asked.append(1) or answers[step]())
    finally:
        release.set()
    stored = record(store)
    assert asked == [1] and reason(line) == name and (stored is None if name == "withdrawn" else stored["reason"] == name)


@pytest.mark.parametrize("report,told", [({}, None), ({"silenced": {DAY}}, False), ({"added": {DAY}}, False), ({"page": "no_half"}, False),
                                         ({"trouble": {"push_failed"}}, True)])
def test_the_note_is_kept_when_the_step_did_something_and_the_owner_is_told_of_trouble(report, told):
    store = InMemoryStateStore()
    night(store, public=Public(store, **report))
    note = store.load_run_record(cm.page_note_id(DAY))
    assert note is None if told is None else note["tell_owner"] is told and note["public"] == Report(**report).line()


def test_a_result_that_the_store_refuses_once_is_stored_at_the_second_try_and_one_that_is_never_stored_is_not_called_public():
    class Refuses(InMemoryStateStore):
        times = 1

        def save_run_record(self, run_id, document):
            if "seconds_total" in document and self.times:
                self.times -= 1
                raise OSError("down")
            super().save_run_record(run_id, document)

    store = Refuses()
    line, store, made = night(store, public=Public(store))
    assert reason(line) == "chosen" and piece_in(store)
    store = Refuses()
    store.times = 2
    line, store, made = night(store, public=Public(store))
    assert reason(line) == "publish_failed" and piece_in(store) is None


# every ending: the stored reason first, then the public step, once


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
    def make(store, public):
        if seeded:
            seed(store)
        return night(store, seeded=False, public=public, deps=dict(deps))[0]
    return make


def _before(setup, **deps):
    """A night that starts from a store that setup has changed."""
    def make(store, public):
        setup(store)
        return night(store, seeded=False, public=public, deps=dict(deps))[0]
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


def _short_list(store):
    seed(store)
    store.save_run_record(withdrawn_list.COUNT_ID, {"kind": withdrawn_list.COUNT_KIND, "ids": ["withdrawn:a"]})


def _jamendo_taken_down(store):
    seed(store)
    store.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})


def _an_unread_entry(store):
    seed(store)
    store.save_run_record("withdrawn:by-request-7", {"run_id": "withdrawn:by-request-7", "kind": "of_a_new_kind"})


def _stale(store, public):
    seed(store)
    return night(store, seeded=False, public=public, deps={"jam": ChangingJamendo(store)})[0]


def _model_files(store, public):
    seed(store)
    return cm.run_night(DAY, store, failing_model_files(), public=public)


def _error(store, public):
    seed(store)

    def broken():
        raise KeyError("secret detail")
    return cm.run_night(DAY, store, broken, public=public)


def _timeout(store, public):
    seed(store)
    release = threading.Event()
    made, factory = deps_for()

    def stuck():
        release.wait(5)
        return made
    line = cm.run_night(DAY, store, stuck, public=public, total_seconds=0.2)
    release.set()
    return line


def _tried_before(store, public):
    night(store)
    return cm.run_night(DAY, store, deps_for()[1], public=public)


# Each ending: what makes it, and whether the public step ends well.
ENDINGS = {
    "chosen": (_plain(), True),
    "publish_failed": (_plain(), False),
    "stale_edition": (_stale, True),
    "nothing_unsaid": (_plain(script=[reply(reading(kind="none", posts=[], quotes=[]))]), True),
    "quote_not_found": (_plain(script=[reply(reading(quotes=["stayed lit", "made up"]))]), True),
    "reply_cut": (_plain(script=[reply('{"kind": "fe', finish="MAX_TOKENS")]), True),
    "reply_unreadable": (_plain(script=[reply("nonsense")]), True),
    "no_title_fits": (_plain(script=[reply(reading()), reply({"titles": []})]), True),
    "none_fits": (_plain(script=[reply(reading()), reply({"titles": [1]}), reply({"pick": None, "why": "no"})]), True),
    "call_failed": (_plain(script=[RuntimeError("down")]), True),
    "spend_refused": (_plain(script=[SpendBlocked("no")]), True),
    "call_limit": (_plain(prices=("0.06",)), True),
    "month_limit": (_before(_with_history("7.61")), True),
    "record_unreadable": (_before(_with_history("lots")), True),
    "archive_missing": (_before(_without_first_part), True),
    "catalogue_missing": (_plain(store=Bytes()), True),
    "catalogue_stale": (_plain(store=catalogue_store("2026-11-01")), True),
    "none_passed_checks": (_plain(jam=FakeJamendo(stream=False)), True),
    "jamendo_unreachable": (_plain(jam=DownJamendo()), True),
    "ledger_not_clean": (_plain(clean=False), True),
    "model_files": (_model_files, True),
    "error": (_error, True),
    "timeout": (_timeout, True),
    "withdrawn": (_before(_taken_down), True),
    "source_withdrawn": (_before(_jamendo_taken_down), True),
    "take_downs_missing": (_before(_short_list), True),
    "take_down_without_a_name": (_before(_an_unread_entry), True),
    "no_new_edition": (_plain(seeded=False), True),
    "already_tried": (_tried_before, True),
}


@pytest.mark.parametrize("name", list(ENDINGS))
def test_every_ending_stores_its_reason_and_then_asks_the_public_step_once(name):
    make, ok = ENDINGS[name]
    store = InMemoryStateStore()
    public = Public(store, current=ok)
    line = make(counted(store), public)
    assert reason(line) == name and len(public.asked) == 1 and public.asked[0] == record(store)
    stored = {"withdrawn": None, "source_withdrawn": None, "no_new_edition": None, "take_downs_missing": None, "already_tried": "chosen",
              "take_down_without_a_name": None,
              "publish_failed": "chosen"}.get(name, name)
    assert (record(store) or {}).get("reason") == stored and bool(piece_in(store)) is (stored == "chosen")


def test_after_a_timeout_the_output_stays_off_and_a_night_that_ended_in_time_turns_it_back_on(monkeypatch):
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
        cm.run_night(DAY, store, factory)
        assert sys.stdout is shown and logging.root.manager.disable == logging.NOTSET
        other = InMemoryStateStore()
        seed(other)
        assert reason(cm.run_night(DAY, other, slow, total_seconds=0.1)) == "timeout"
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


def test_a_start_for_a_withdrawn_date_ends_as_withdrawn_before_any_call_and_stores_nothing():
    store = InMemoryStateStore()
    seed(store)
    withdrawn(store, DAY, "https://www.jamendo.com/track/9/x", "Someone")
    line, store, made = night(store, seeded=False)
    assert reason(line) == "withdrawn" and " calls=0 " in line and made.raw_client.prompts == []
    assert record(store) is None


@pytest.mark.parametrize("told,ending", [
    ({"kind": "music_withdrawn", "names": "night", "date": DAY}, "withdrawn"), ({"kind": "music_withdrawn", "date": DAY, "maker": "Someone"}, "withdrawn"),
    ({"kind": "page_withdrawn", "date": DAY}, "withdrawn"), ({"kind": "music_withdrawn", "names": "source", "source": "Jamendo"}, "source_withdrawn"),
    ({"kind": "all_jamendo_withdrawn"}, "source_withdrawn")],
    ids=["night", "old record", "page", "source", "all"])
@pytest.mark.parametrize("when", ["before", "during"])
def test_a_night_taken_down_under_any_name_is_never_paid_and_never_goes_out(told, ending, when):
    store = counted(InMemoryStateStore())
    seed(store)
    made, factory = deps_for()
    answer = made.raw_client.generate_content

    def generate_content(**kwargs):
        reply = answer(**kwargs)
        if not made.raw_client.script:
            withdrawn_list.take_down(store, "withdrawn:by-request-7", told)
        return reply

    if when == "before":
        withdrawn_list.take_down(store, "withdrawn:by-request-7", told)
    made.raw_client.generate_content = generate_content
    line = cm.run_night(DAY, store, factory)
    assert reason(line) == ending and (" calls=0 " if when == "before" else " calls=3 ") in line
    assert record(store) is None if when == "before" else "piece" not in record(store)


@pytest.mark.parametrize("told", [{"kind": "of_a_new_kind"}, {"kind": "music_withdrawn", "names": "photograph"}], ids=["a kind that nobody reads", "names nothing"])
def test_an_entry_that_cannot_be_understood_stops_a_night_before_the_first_call_and_one_that_comes_later_costs_no_paid_piece(told):
    unread = {"run_id": "withdrawn:by-request-7", **told}
    store = counted(InMemoryStateStore())
    store.save_run_record("withdrawn:by-request-7", unread)
    line, store, made = night(store)
    assert reason(line) == "take_down_without_a_name" and " calls=0 " in line and made.raw_client.prompts == [] and record(store) is None
    withdrawn_list.undo(store, "withdrawn:by-request-7", by="the owner")
    made, factory = deps_for()
    answer = made.raw_client.generate_content

    def generate_content(**kwargs):
        store.save_run_record("withdrawn:by-request-8", {**unread, "run_id": "withdrawn:by-request-8"})
        return answer(**kwargs)

    made.raw_client.generate_content = generate_content
    line = cm.run_night(DAY, store, factory, public=Public(store, current=False))
    assert reason(line) == "publish_failed" and " calls=3 " in line and record(store)["reason"] == "chosen" and piece_in(store)


@pytest.mark.parametrize("key,told", [(f"withdrawn:{DAY}", {"kind": "page_withdrawn", "date": DAY}), ("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})])
def test_a_night_whose_take_down_was_undone_is_chosen_for_as_any_other_and_keeps_its_candidates(key, told):
    store = counted(InMemoryStateStore())
    withdrawn_list.take_down(store, key, told)
    withdrawn_list.undo(store, key, by="the owner")
    line, store, made = night(store)
    assert reason(line) == "chosen" and made.candidate_store.data


def test_a_withdrawn_track_is_not_offered_again_on_any_other_night():
    store = InMemoryStateStore()
    for n in range(1, 7):
        withdrawn(store, f"2026-11-0{n}", f"https://www.jamendo.com/track/{n}/the-name", "Someone Else")
    line, store, made = night(store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_track_of_a_night_whose_whole_page_was_taken_down_is_not_offered_again():
    store = InMemoryStateStore()
    for n in range(1, 7):
        withdrawn(store, f"2026-11-0{n}", f"https://www.jamendo.com/track/{n}/the-name", "Someone Else", "page_withdrawn")
    line, store, made = night(store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_maker_of_a_night_whose_whole_page_was_taken_down_is_not_offered_again():
    store = InMemoryStateStore()
    withdrawn(store, "2026-11-01", "https://www.jamendo.com/track/99/x", "A Maker", "page_withdrawn")
    line, store, made = night(store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_withdrawn_maker_is_not_offered_again_whatever_the_case_of_the_name():
    store = InMemoryStateStore()
    withdrawn(store, "2026-11-01", "https://www.jamendo.com/track/99/x", " a MAKER ")
    line, store, made = night(store)
    assert reason(line) == "none_passed_checks" and record(store)["refusals"][0]["why"] == "withdrawn"


def test_a_withdrawal_of_another_track_and_maker_changes_nothing():
    store = InMemoryStateStore()
    withdrawn(store, "2026-11-01", "https://www.jamendo.com/track/99/x", "Someone Else")
    line, *_ = night(store)
    assert reason(line) == "chosen"


def test_the_nightly_job_refuses_every_store_but_firestore_before_it_builds_anything(monkeypatch, capsys):
    monkeypatch.setenv(cm.SWITCH, "1")
    monkeypatch.setattr("src.state_store.get_state_store", lambda repo_root: InMemoryStateStore())
    monkeypatch.setattr(cm, "run_night", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))
    assert cm.main(["--date", DAY]) == 0
    assert capsys.readouterr().out.split()[0] == "soundtrack=wrong_store"


def test_while_all_jamendo_is_withdrawn_a_start_ends_as_source_withdrawn_before_any_call_and_stores_nothing():
    store = InMemoryStateStore()
    seed(store)
    store.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    line, store, made = night(store, seeded=False)
    assert reason(line) == "source_withdrawn" and " calls=0 " in line and made.raw_client.prompts == []
    assert record(store) is None


def failing_model_files():
    from src.sound import choice

    def factory():
        raise choice.Stop("model_files")
    return factory


def test_a_night_whose_model_files_are_wrong_ends_its_record_as_model_files_with_no_call():
    store = InMemoryStateStore()
    seed(store)
    line = cm.run_night(DAY, store, failing_model_files())
    assert reason(line) == "model_files" and " calls=0 " in line
    assert record(store)["reason"] == "model_files" and record(store)["held_usd"] == []


def test_a_second_start_after_model_files_is_allowed_and_a_second_start_after_another_end_is_not():
    store = InMemoryStateStore()
    seed(store)
    cm.run_night(DAY, store, failing_model_files())
    line, store, made = night(store, seeded=False)
    assert reason(line) == "chosen" and record(store)["reason"] == "chosen"
    again, store, made = night(store, seeded=False)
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


def test_two_overlapping_starts_after_model_files_pay_for_one_night_only():
    first = {}

    def other(store):
        first["line"], _, first["made"] = night(store, seeded=False)

    store = RacedStore(other)
    store.raced = True
    seed(store)
    cm.run_night(DAY, store, failing_model_files())
    store.raced = False
    line, _, made = night(store, seeded=False)
    assert reason(first["line"]) == "chosen" and len(first["made"].raw_client.prompts) == 3
    assert reason(line) == "already_tried" and made.raw_client.prompts == []
    assert record(store)["reason"] == "chosen" and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_a_night_is_paid_for_once_even_when_a_delete_of_its_record_is_sent_again_after_a_late_answer():
    paid = []

    class Late(InMemoryStateStore):
        """The client sends a delete again when the answer to it comes late: here, after another start has paid."""

        armed = True

        def delete_run_record(self, run_id):
            super().delete_run_record(run_id)
            if run_id == cm.run_id(DAY) and self.armed:
                self.armed = False
                made, factory = deps_for()
                line = cm.run_night(DAY, self, factory)
                paid.append((reason(line), len(made.raw_client.prompts)))
                super().delete_run_record(run_id)

    store = Late()
    seed(store)
    cm.run_night(DAY, store, failing_model_files())
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory)
    paid.append((reason(line), len(made.raw_client.prompts)))
    assert sum(calls for _, calls in paid) == 3 and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_a_start_that_replaces_the_record_of_model_files_never_deletes_it():
    class NoDelete(InMemoryStateStore):
        def delete_run_record(self, run_id):
            raise AssertionError("deleted " + run_id)

    store = NoDelete()
    seed(store)
    cm.run_night(DAY, store, failing_model_files())
    line, store, made = night(store, seeded=False)
    assert reason(line) == "chosen" and record(store)["reason"] == "chosen"


def test_a_later_start_after_a_second_model_files_end_is_allowed_again():
    store = InMemoryStateStore()
    seed(store)
    for _ in range(2):
        cm.run_night(DAY, store, failing_model_files())
    line, store, made = night(store, seeded=False)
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


@pytest.mark.parametrize("word,asked", [("failed", 1), ("model_files", 1), ("rebuilt", 0), ("fresh", 0), ("source_withdrawn", 0)])
def test_the_owner_s_notice_is_thought_of_only_after_a_rebuild_that_failed(monkeypatch, capsys, word, asked):
    store, order = main_with(monkeypatch, rebuild=lambda: word)
    seen = []
    monkeypatch.setattr("scripts.build_music_catalogue.tell_owner", lambda state, today: seen.append(state))
    assert cm.main(["--date", DAY]) == 0 and seen == [store] * asked


def test_the_owner_s_notice_is_thought_of_when_no_time_or_too_little_was_left(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr("scripts.build_music_catalogue.tell_owner", lambda state, today: seen.append(state))
    for word in ("no_time", "timeout"):
        store, order = main_with(monkeypatch)
        monkeypatch.setattr(cm, "refresh_catalogue", lambda *a: word)
        assert cm.main(["--date", DAY]) == 0 and seen.pop() is store


def test_a_notice_that_hangs_is_cut_and_one_without_time_is_not_begun(monkeypatch, capsys):
    begun, never = [], threading.Event()
    monkeypatch.setattr("scripts.build_music_catalogue.tell_owner", lambda state, today: begun.append(state) or never.wait(20))
    store, order = main_with(monkeypatch, rebuild=lambda: "failed")
    monkeypatch.setattr(cm, "NOTICE_SECONDS", 0.05)
    started = time.monotonic()
    assert cm.main(["--date", DAY]) == 0 and time.monotonic() - started < 10 and begun == [store]
    never.set()
    cm.tell_owner(store, datetime.date(2026, 12, 18), 0.0)
    assert begun == [store]


@pytest.mark.parametrize("spent,given", [(60, [30]), (660, [30]), (680, [10]), (700, [])])
def test_the_notice_gets_no_more_than_half_of_the_job_s_margin_and_nothing_when_that_is_used_up(monkeypatch, capsys, spent, given):
    store, order = main_with(monkeypatch)
    clock, asked = [1000.0], []
    monkeypatch.delenv(cm.JOB_STARTED, raising=False)  # the setup counts as 180 of the job's 900 seconds, and its margin is 60
    monkeypatch.setattr(cm, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    monkeypatch.setattr(cm, "refresh_catalogue", lambda *a: clock.append(clock.pop() + spent) or "timeout")
    monkeypatch.setattr(cm, "run_with_budget", lambda fn, seconds, name: asked.append(round(seconds)) or True)
    assert cm.main(["--date", DAY]) == 0 and asked == given


@pytest.mark.parametrize("word", ["error", "timeout", "wrong_store", "source_withdrawn"])
def test_no_rebuild_after_a_night_that_did_not_reach_its_record_or_after_the_source_was_withdrawn(monkeypatch, capsys, word):
    store, order = main_with(monkeypatch, line=f"soundtrack={word} calls=0 held=0.00000 seconds=0\n")
    assert cm.main(["--date", DAY]) == 0
    assert order == ["night"] and capsys.readouterr().out.count("catalogue=") == 0


def test_no_rebuild_with_the_switch_off(monkeypatch, capsys):
    store, order = main_with(monkeypatch, switch="0")
    assert cm.main(["--date", DAY]) == 0 and order == [] and capsys.readouterr().out == ""


# The job's time: every limit together ends 60 seconds before the job does, counted from the job's own start.


def time_given(monkeypatch, started, now=10_000.0, switch="1", asked=None):
    """What main gives the night when the job's start is told like this; None when it starts no night."""
    main_with(monkeypatch)
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", switch)
    monkeypatch.delenv(cm.JOB_STARTED, raising=False)
    if started is not None:
        monkeypatch.setenv(cm.JOB_STARTED, started)
    given = []
    monkeypatch.setattr(cm, "run_night", lambda *a, total_seconds, **k: given.append(total_seconds) or GOOD_LINE.strip())
    monkeypatch.setattr(cm, "refresh_catalogue", lambda *a: None)
    monkeypatch.setattr(cm, "make_right", lambda root, store, **how: (asked if asked is not None else []).append(how) or Report())
    monkeypatch.setattr(cm, "time", SimpleNamespace(monotonic=lambda: 50.0, time=lambda: now))
    assert cm.main(["--date", DAY]) == 0
    return given[0] if given else None


NO_TIME = "soundtrack=no_time calls=0 held=0.00000 seconds=0\n" + Report().line() + "\n"


@pytest.mark.parametrize("switch", ["1", "0"])
@pytest.mark.parametrize("age", [0, 180, 390])
def test_the_night_the_public_step_and_the_last_writes_end_a_minute_before_the_job(monkeypatch, age, switch):
    night_seconds = time_given(monkeypatch, str(10_000.0 - age), switch=switch)
    assert 0 < night_seconds <= cm.TOTAL_SECONDS
    assert age + night_seconds + cm._public_seconds() + 3 * cm.WRITE_SECONDS <= 900 - 60


@pytest.mark.parametrize("switch", ["1", "0"])
def test_a_job_with_too_little_time_for_the_night_answers_the_take_downs_only_and_starts_no_night(monkeypatch, capsys, switch):
    asked = []
    given = time_given(monkeypatch, str(10_000.0 - 750), switch=switch, asked=asked)
    assert given is None and capsys.readouterr().out == NO_TIME
    assert callable(asked[0].pop("clean"))
    assert asked == [{"music": False, "pages": False, "seconds": 900 - 60 - 750 - cm.WRITE_SECONDS}]


def test_main_gives_the_public_step_both_switches_and_prints_its_line_after_the_night_s(monkeypatch, capsys):
    for switch in ("1", "0"):
        main_with(monkeypatch)
        monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", switch)
        monkeypatch.setenv(cm.JOB_STARTED, str(time.time()))
        asked = []
        monkeypatch.setattr(cm, "make_right", lambda root, store, **how: asked.append((root, how)) or Report(added={DAY}))
        monkeypatch.setattr(cm, "run_night", lambda *a, public, **k: public() and GOOD_LINE.strip())
        assert cm.main(["--date", DAY]) == 0
        assert asked[0][0] == cm.ROOT and asked[0][1]["music"] is True and asked[0][1]["pages"] is (switch == "1")
        assert capsys.readouterr().out.startswith(GOOD_LINE + Report(added={DAY}).line() + "\n")


@pytest.mark.parametrize("told", [None, "", "soon", "nan", "inf", "10060"])
def test_a_start_that_is_not_told_or_cannot_be_true_counts_as_a_job_with_a_long_installation(monkeypatch, told):
    for switch in ("1", "0"):
        assert time_given(monkeypatch, told, switch=switch) == time_given(monkeypatch, str(10_000.0 - cm.SETUP_SECONDS), switch=switch)


@pytest.mark.parametrize("switch,last", [("1", 400), ("0", 570)])
def test_a_night_may_start_as_late_as_this_after_the_job_began_and_not_a_second_later(monkeypatch, capsys, switch, last):
    assert time_given(monkeypatch, str(10_000.0 - last), switch=switch) == cm.MIN_NIGHT_SECONDS
    assert time_given(monkeypatch, str(10_000.0 - last - 1), switch=switch) is None


@pytest.mark.parametrize("age", [900, 901, 3000, 10_000])
def test_a_job_that_is_told_to_be_as_old_as_its_limit_or_older_starts_no_night(monkeypatch, capsys, age):
    assert time_given(monkeypatch, str(10_000.0 - age), switch="0") is None
    assert capsys.readouterr().out == NO_TIME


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
def test_the_last_two_writes_have_a_limit_and_a_write_that_hangs_costs_the_wait_only(monkeypatch, what):
    monkeypatch.setattr(cm, "WRITE_SECONDS", 0.2)
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    final = lambda record: "seconds_total" in record if what.startswith("the night") else record.get("kind") == cm.PAGE_NOTE_KIND
    store = Hangs(final)
    seed(store)
    began = time.monotonic()
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory, public=lambda: Report(current=True, added={DAY}))
    store.release.set()
    assert time.monotonic() - began < 3
    # A result that is not known to be stored is not called public.
    assert reason(line) == ("publish_failed" if what.startswith("the night") else "chosen")


def test_a_job_with_too_little_time_left_starts_no_night_and_stores_nothing_so_a_later_job_can(monkeypatch, capsys):
    assert time_given(monkeypatch, str(10_000.0 - 500)) is None
    assert capsys.readouterr().out == NO_TIME


def test_the_rebuild_too_ends_a_minute_before_the_job_counted_from_its_start(monkeypatch):
    main_with(monkeypatch)
    given = []
    monkeypatch.setenv(cm.JOB_STARTED, "9910")
    monkeypatch.setattr(cm, "refresh_catalogue", lambda st, line, today, seconds: given.append(seconds))
    monkeypatch.setattr(cm, "time", SimpleNamespace(monotonic=lambda: 50.0, time=lambda: 10_000.0))
    assert cm.main(["--date", DAY]) == 0
    assert given == [min(cm.REBUILD_SECONDS, 900 - 60 - 90)]


# A word that the public files would refuse is refused before the first paid call; names are compared in one form of the letters.


@pytest.mark.parametrize("word", ["Lantern ", " Lantern", "Lan" + chr(173) + "tern", "Lan" + chr(8203) + "tern"])
def test_a_word_with_an_outer_space_or_a_hidden_character_is_refused_before_any_call(word):
    store = InMemoryStateStore()
    seed(store, word=word)
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory)
    assert reason(line) == "not_public" and " calls=0 " in line and made.raw_client.prompts == []
    assert record(store)["reason"] == "not_public" and record(store)["held_usd"] == [] and piece_in(store) is None


def test_a_plain_word_is_still_chosen_for():
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    made, factory = deps_for()
    assert reason(cm.run_night(DAY, store, factory)) == "chosen"


def test_a_makers_name_in_decomposed_letters_is_named_by_a_take_down_in_composed_letters():
    import unicodedata
    from src.sound import withdrawn as marks
    composed = "Zo" + chr(235) + " Maker"
    decomposed = unicodedata.normalize("NFD", composed)
    assert composed != decomposed
    for kept, offered in ((decomposed, composed), (composed, decomposed)):
        assert marks.names(marks.withdrawn_marks([{"track": None, "maker": kept}]), None, offered)


def test_a_chosen_night_reads_the_take_downs_before_the_calls_and_again_before_its_result_is_stored():
    """And the night's edition twice, at the same two times; and the names once more for the private part. Nothing else is read."""
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    reads = []
    real = store.load_run_records
    store.load_run_records = lambda **kwargs: reads.append(kwargs.get("kind")) or real(**kwargs)
    made, factory = deps_for()
    cm.run_night(DAY, store, factory)
    assert sorted(reads, key=str) == [None, None, None, "daily_run", "daily_run", cm.KIND]


def test_a_list_of_take_downs_that_is_not_trusted_stops_the_night_before_it_pays_and_leaves_it_for_a_later_start():
    store = InMemoryStateStore()
    _short_list(store)
    line, store, made = night(store, seeded=False)
    assert reason(line) == "take_downs_missing" and made.raw_client.prompts == [] and record(store) is None


def test_a_list_that_is_not_trusted_after_the_calls_keeps_the_paid_piece_for_the_public_step_to_judge():
    store = InMemoryStateStore()
    seed(store)
    made, factory = deps_for()
    answer = made.raw_client.generate_content

    def generate_content(**kwargs):
        store.save_run_record(withdrawn_list.COUNT_ID, {"kind": withdrawn_list.COUNT_KIND, "ids": ["withdrawn:a"]})
        return answer(**kwargs)

    made.raw_client.generate_content = generate_content
    assert reason(cm.run_night(DAY, store, factory)) == "chosen" and piece_in(store)
