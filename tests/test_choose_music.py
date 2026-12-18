"""The night's entry: every reason, the files, the push, the limits. Fakes only; nothing is sent or paid for."""
from __future__ import annotations

import datetime
import io
import json
import logging
import re
import sys
import threading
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


def deps_for(script=None, *, prices=("0.03", "0.03", "0.03"), clean=True, store=None, join=None, jam=None, day=DAY):
    raw = Raw(*(good() if script is None else script))
    made = SimpleNamespace(
        raw_client=raw, base_guard=LedgerGuard(*prices, clean=clean), catalogue_store=store or catalogue_store(day),
        embed=embed, model="m", revision="r", jamendo=jam or FakeJamendo(), join=join or (lambda d: "no_join"),
        clock=lambda: 0.0)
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
    history(store, "2026-12-01", ["4.60"])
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


def with_join(tmp_path, answer):
    (tmp_path / "data/listen").mkdir(parents=True)
    for name in ("data/listen/2026-12-19.json", "data/plate-a.png", "data/plate-b.png"):
        (tmp_path / name).write_text("x")
    return night(tmp_path, deps={"join": answer})


def test_the_join_may_add_up_to_three_public_files_to_the_push(tmp_path):
    names = ["data/listen/2026-12-19.json", "data/plate-a.png", "data/plate-b.png", "data/plate-c.png"]
    line, store, made, push = with_join(tmp_path, lambda day: names)
    assert reason(line) == "chosen" and push.calls[0][0][2:] == names[:3] and len(push.calls[0][0]) == 5


@pytest.mark.parametrize("answer", [lambda d: "no_half", lambda d: None, lambda d: ["../secret", "/etc/passwd", "data/none.json"],
                                    lambda d: (_ for _ in ()).throw(RuntimeError("join down"))])
def test_a_join_that_gives_a_reason_or_fails_never_stops_the_two_files(tmp_path, answer):
    line, store, made, push = with_join(tmp_path, answer)
    assert reason(line) == "chosen" and push.calls[0][0] == ["data/soundtrack.json", "data/soundtrack_recording.json"]


def test_the_join_s_reason_is_kept_in_the_private_record(tmp_path):
    line, store, made, push = with_join(tmp_path, lambda day: "no_half")
    assert record(store)["join"] == "no_half"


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


def withdrawn(store, day, track, maker):
    store.save_run_record(f"withdrawn:{day}", {"kind": "music_withdrawn", "date": day, "track": track, "maker": maker,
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


GOOD_LINE = "soundtrack=chosen calls=3 held=0.09000 seconds=1\n"


def main_with(monkeypatch, line=GOOD_LINE, rebuild=None, seconds=None, switch="1"):
    store = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    monkeypatch.setenv(cm.SWITCH, switch)
    monkeypatch.setattr("src.state_store.get_state_store", lambda repo_root: store)
    order = []

    def ran(day, st, make):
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
    return store, order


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
