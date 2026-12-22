"""Feed health and the one email. Off by default, and on it changes no post."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from scripts import source_health as report
from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import collectors, intake, source_health
from src.zeitgeist.methodology import load_orbit_config
from src.zeitgeist.orbit_roster import select_instagram_batch
from src.zeitgeist.collectors import IngestionUnavailable
from tests.test_intake import _collect, _live_fixture, _raises, _store

ROOT = Path(report.__file__).resolve().parents[1]
NOW = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
FEEDS = [{"id": "writer", "url": "https://writer.test/feed", "tier": "O1", "bucket": "ORBIT", "origin": "curated_O1_O3"},
         {"id": "paper", "url": "https://paper.test/feed", "tier": "M2", "bucket": "MACRO", "origin": "curated_M1_M3"}]


@pytest.fixture(autouse=True)
def _switches_unset(monkeypatch):
    for name in (*intake.SWITCHES, source_health.HEALTH, source_health.COUNTS):
        monkeypatch.delenv(name, raising=False)


def _on(monkeypatch):
    monkeypatch.setenv(source_health.HEALTH, "1")


def _post(days=0.0, **more):
    return {"published_at": (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"), "date_known": True, **more}


def _rss(*links, at=None):
    """A feed with one post for each link, dated an hour ago."""
    stamp = ((at or datetime.now(timezone.utc)) - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return "<rss><channel>" + "".join(f"<item><title>{link}</title><link>https://example.test/{link}</link>"
                                      f"<pubDate>{stamp}</pubDate></item>" for link in links) + "</channel></rss>"


def _web(monkeypatch, answers):
    """Each feed address answers with a text, a status or an error. The collector itself is the real one."""
    class Client:
        def __init__(self, **_): ...
        def __enter__(self): return self
        def __exit__(self, *_): ...
        def get(self, url, **_):
            answer = answers[url.split("/")[2].removesuffix(".test")]
            if isinstance(answer, Exception):
                raise answer
            status, text = (answer, "") if isinstance(answer, int) else (200, answer)
            return httpx.Response(status, text=text, request=httpx.Request("GET", url))
    monkeypatch.setattr(collectors, "httpx", SimpleNamespace(**{**vars(httpx), "Client": Client}))


def _read():
    return source_health.read_feeds({"feeds": FEEDS}, datetime.now(timezone.utc), collectors.fetch_all_curated_feeds)


# What healthy means


@pytest.mark.parametrize("answer, expected", [
    ([_post(29)], "ok"),
    ([_post(31)], "quiet since 2026-10-31"),
    ([_post(31), _post(1)], "ok"),
    ([], "empty"),
    ([_post(date_known=False)], "no dates"),
    ([_post(40), _post(date_known=False)], "quiet since 2026-10-22"),
    ([_post(-400)], "no dates"),
    ([_post(-400), _post(40)], "quiet since 2026-10-22"),
    ("refused 403", "refused 403"),
])
def test_a_feed_is_healthy_when_it_gives_a_dated_post_from_the_last_thirty_days(answer, expected):
    assert source_health.state(answer, NOW) == expected


@pytest.mark.parametrize("answer, reason", [
    (403, "refused 403"), (httpx.ConnectTimeout("slow"), "no answer (ConnectTimeout)"),
    ("<rss><broken", "empty (200, text/plain, 12 bytes)"), ("", "empty (200, text/plain, 0 bytes)"),
    ("{not json", "unreadable (JSONDecodeError)"), (_rss(), "empty (200, text/plain, 30 bytes)")])
def test_the_log_says_why_a_feed_gave_nothing(monkeypatch, answer, reason):
    _web(monkeypatch, {"writer": answer, "paper": _rss("story")})
    today = _read()
    assert [row["source_id"] for row in today[0]] == ["paper"] and today[1] is None
    _on(monkeypatch)
    rows, log = _read()
    assert [row["url"] for row in rows] == [row["url"] for row in today[0]]
    assert log == {"feeds": {"writer": reason}}


def test_a_feed_that_repeats_another_feeds_link_is_still_healthy(monkeypatch):
    _web(monkeypatch, {"writer": _rss("story"), "paper": _rss("story")})
    _on(monkeypatch)
    rows, log = _read()
    assert len(rows) == 1 and log == {"feeds": {}}


def test_a_fault_in_the_check_leaves_the_posts_and_is_logged(monkeypatch, caplog):
    _web(monkeypatch, {"writer": _rss("one"), "paper": _rss("two")})
    _on(monkeypatch)
    monkeypatch.setattr(source_health, "state", lambda *_: 1 / 0)
    rows, log = _read()
    assert len(rows) == 2 and log is None and "ZeroDivisionError" in caplog.text


# The email


def _nights(part, statuses):
    return {f"2026-12-{day:02d}": {part: {} if status is None else {"one": status}} for day, status in enumerate(statuses, 1)}


@pytest.mark.parametrize("part, statuses, expected", [
    ("feeds", ["refused 403"] * 7, 7),
    ("feeds", ["refused 403", None, "empty", "no answer (ConnectTimeout)"], 2),
    ("feeds", ["refused 403", "quiet since 2026-01-01"], 0),
    ("accounts", ["failed", "read", "failed", "not-read", "failed"], 2),
    ("accounts", ["failed", "empty"], 0),
])
def test_only_failures_in_a_row_are_counted(part, statuses, expected):
    assert source_health.nights_failing(_nights(part, statuses), part, "one") == expected


def _told(part, statuses, notify=lambda **_: True):
    """On which nights, counted from 1, the email goes out."""
    store, nights = InMemoryStateStore(), _nights(part, statuses)
    out = []
    for count, date in enumerate(nights, 1):
        document = store.load_calibration(intake.LOG_DOCUMENT) or {}
        store.save_calibration(intake.LOG_DOCUMENT, {**document, "nights": dict(list(nights.items())[:count])})
        if source_health.tell_owner(store, notify=notify):
            out.append(count)
    return out


@pytest.mark.parametrize("part, statuses, expected", [
    ("feeds", ["refused 403"] * 12, [7]),
    ("feeds", ["refused 403"] * 8 + [None] + ["empty"] * 8, [7, 16]),
    ("accounts", ["failed"] * 7 + ["not-read", "failed", "not-read"], [7]),
    ("accounts", ["failed", "not-read"] * 7, [13]),
    ("feeds", ["quiet since 2026-01-01"] * 9, []),
    ("feeds", ["no dates"] * 9, []),
])
def test_the_owner_is_told_once_until_the_source_works_again(monkeypatch, part, statuses, expected):
    assert _told(part, statuses) == []
    _on(monkeypatch)
    assert _told(part, statuses) == expected


def test_an_email_that_could_not_be_sent_is_tried_again_the_next_night(monkeypatch):
    _on(monkeypatch)
    answers = iter([False, True])
    assert _told("feeds", ["refused 403"] * 9, notify=lambda **_: next(answers)) == [8]


def test_the_owner_is_told_once_when_the_account_list_could_not_be_read(monkeypatch):
    _on(monkeypatch)
    store, nights, sent = InMemoryStateStore(), {}, []
    for day, used in enumerate(["private", "copy of 2026-12-01", "copy of 2026-12-01", "private", "public-after-failure"], 1):
        nights[f"2026-12-{day:02d}"] = {"list": used}
        document = store.load_calibration(intake.LOG_DOCUMENT) or {}
        store.save_calibration(intake.LOG_DOCUMENT, {**document, "nights": nights})
        source_health.tell_owner(store, notify=lambda **call: sent.append((day, call["code"])) or True)
    assert sent == [(2, "account-list-unreadable"), (5, "account-list-unreadable")]


@pytest.mark.parametrize("refused", ["sources-failing", "account-list-unreadable"])
def test_two_emails_on_one_night_do_not_depend_on_each_other(monkeypatch, refused):
    _on(monkeypatch)
    store, sent = InMemoryStateStore(), []
    nights = {date: {**night, "list": "copy of 2026-11-30"} for date, night in _nights("feeds", ["refused 403"] * 7).items()}
    store.save_calibration(intake.LOG_DOCUMENT, {"nights": nights})
    source_health.tell_owner(store, notify=lambda **call: sent.append(call["code"]) or call["code"] != refused)
    assert sent == ["sources-failing", "account-list-unreadable"]
    source_health.tell_owner(store, notify=lambda **call: sent.append(call["code"]) or True)
    assert sent[2:] == [refused]
    source_health.tell_owner(store, notify=lambda **call: sent.append(call["code"]) or True)
    assert len(sent) == 3


@pytest.mark.parametrize("code", ["sources-failing", "account-list-unreadable", "feeds-alone", "feeds-alone-over"])
def test_the_email_text_is_fixed_and_known_to_the_alert(code):
    from src.zeitgeist.owner_reasons import REASONS, resolve
    assert resolve(stage="sources", code=code) == (code, REASONS[code])


def test_the_email_about_a_failing_source_points_to_the_line_the_collector_logs(caplog):
    from src.zeitgeist.owner_reasons import REASONS

    client = SimpleNamespace(get=_raises(OSError("down")))
    collectors._fetch_single_feed(client, FEEDS[0], 1.0, datetime.now(timezone.utc))
    phrase = REASONS["sources-failing"].fix.split('"')[1]
    assert any(line.startswith(f"{phrase} {FEEDS[0]['id']} ") for line in caplog.messages)


# Every account gets its turn


@pytest.mark.parametrize("count", range(1, 29))
def test_every_chosen_account_is_read_at_least_every_second_night(count):
    names, last, cursor = [f"account_{n}" for n in range(count)], {}, 0
    for night in range(40):
        for name in select_instagram_batch({"curated_o3_cursor": cursor}, names, chosen_limit=intake.ACCOUNTS_A_NIGHT):
            assert night - last.get(name, -1) <= 2
            last[name] = night
        cursor = (cursor + 8) % count
        assert all(night - last.get(name, -1) < 2 for name in names)


# In the edition


def _night(monkeypatch, folder, answers, **stored):
    folder.mkdir()
    saved, store = {}, _store(handles=["demo"])
    monkeypatch.setattr(pipeline, "load_orbit_config", lambda path: {**load_orbit_config(path), "feeds": FEEDS})
    monkeypatch.setattr(pipeline, "embed_missing_items", lambda rows, **_: [{**row, "embedding_f16": "new"} for row in rows])
    _web(monkeypatch, answers)
    items, health = _collect(monkeypatch, folder, None, store, saved=saved,
                             fetch_feeds=collectors.fetch_all_curated_feeds, **stored)
    return [item.source_id for item in items], saved, health, store


def test_recording_health_changes_only_the_private_log(monkeypatch, tmp_path):
    """The posts grouped, the posts stored and the counts that stop a thin night are the same."""
    answers = {"writer": 403, "paper": _rss("one", "two", at=datetime(2026, 10, 29, 17, tzinfo=timezone.utc))}
    told = []
    monkeypatch.setattr(source_health, "tell_owner", told.append)
    items, saved, health, store = _night(monkeypatch, tmp_path / "off", answers)
    assert store.load_calibration(intake.LOG_DOCUMENT) is None and told == []
    assert items.count("paper") == 2 and health["publishable"] is True
    _on(monkeypatch)
    again = _night(monkeypatch, tmp_path / "on", answers)
    strip = lambda rows: {key: {k: v for k, v in row.items() if "fetched" not in k} for key, row in rows.items()}
    assert (again[0], strip(again[1]), again[2]) == (items, strip(saved), health)
    (night,) = again[3].load_calibration(intake.LOG_DOCUMENT)["nights"].values()
    assert night["feeds"] == {"writer": "refused 403"} and told == [again[3]]


@pytest.mark.parametrize("name", ["daily_zeitgeist.yml", "private_run.yml", "comparison_run.yml"])
def test_every_switch_in_the_workflows_has_a_line_of_its_own(name):
    lines = (ROOT / ".github/workflows" / name).read_text().splitlines()
    switches = [line.strip() for line in lines if "{{ vars.ZEITGEIST_" in line]
    assert "ZEITGEIST_SOURCE_HEALTH: " + chr(36) + "{{ vars.ZEITGEIST_SOURCE_HEALTH || '0' }}" in switches
    assert all(line.count("{{ vars.ZEITGEIST_") == 1 for line in switches)


# The command


def test_the_command_lists_what_is_down_and_refuses_to_run_where_the_log_is_public(monkeypatch, capsys):
    nights = {f"2026-12-0{day}": {"feeds": {"writer": "refused 403"}, "accounts": {"one": "failed", "two": "read"},
                                  "silent": ["two"]} for day in (1, 2)}
    text = "\n".join(report.lines(nights))
    assert "writer: refused 403, 2 nights in a row" in text
    assert "1 of 2 chosen accounts are failing" in text and "one: failed on the last 2 nights" in text
    assert "not checked" in report.lines({"2026-12-01": {}})[0] and "No night" in report.lines({})[0]
    monkeypatch.setattr(report, "get_state_store", lambda **_: pytest.fail("the store was opened"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert report.main() == 2 and "Refused" in capsys.readouterr().out


# The public line of counts

DATE = "2026-12-01"
RESERVED = {"feeds": FEEDS, "reserve_feeds": [{"kind": "k", "for": ["writer"], "feeds": [{"id": "reserve_one"}, {"id": "reserve_two"}]}]}


def _logged(**over):
    store = InMemoryStateStore()
    night = {"chosen": ["zq_ann", "zq_bob", "zq_cy", "zq_di"], "asked": ["zq_ann", "zq_bob", "zq_cy"],
             "posts": [{"source_id": "o3_ig_zq_ann"}], "failed": {"zq_bob"}, "rows": [], "health": {"instagram": "live"},
             "reason": None, "source": "private",
             "feeds": {"feeds": {"writer": "refused 500", "reserve_two": "refused 404", "paper": "quiet since 2026-10-01"},
                       "stand_ins": {"reserve_one": "writer"}}, **over}
    intake.log_night(store, DATE, **night)
    return store


def test_the_line_counts_every_source_and_names_none():
    line = source_health.night_line(_logged(), DATE, RESERVED)
    assert line == ("[sources] list=private accounts=4 read=1 empty=1 failed=1 not_read=1 silent=0 kept_copy=1 "
                    "feeds_down=1 reserves_in=1 reserves_down=1")


@pytest.mark.parametrize("source, shown", [("copy of 2026-11-30", "copy"), ("public", "public"), ("public-after-failure", "failed"),
                                           ("zq_ann", "failed")])
def test_the_line_says_where_the_list_came_from_in_a_fixed_word(source, shown):
    line = source_health.night_line(_logged(source=source), DATE, RESERVED)
    assert line.startswith(f"[sources] list={shown} ") and "kept_copy=0" in line and "zq" not in line


@pytest.mark.parametrize("document", [None, {}, {"nights": {"2026-11-30": {}}}, {"nights": {DATE: {"accounts": ["zq_ann"]}}},
                                      {"nights": {DATE: {"accounts": {"zq_ann": "zq_bob"}, "list": 7}}}])
def test_a_night_that_was_not_stored_or_is_damaged_never_stops_the_run_and_shows_no_text(document):
    store = SimpleNamespace(load_calibration=lambda name: document)
    line = source_health.night_line(store, DATE, RESERVED)
    assert line.startswith("[sources] unknown error_class=") and "zq" not in line


def test_an_account_state_nobody_knows_is_counted_and_not_shown():
    store = SimpleNamespace(load_calibration=lambda name: {"nights": {DATE: {"accounts": {"a": "zq_ann"}, "list": "private"}}})
    line = source_health.night_line(store, DATE, {})
    assert "accounts=1 read=0" in line and "zq" not in line


@pytest.mark.parametrize("on", [True, False])
def test_a_real_night_prints_the_line_once_and_only_when_asked(monkeypatch, tmp_path, capsys, on):
    monkeypatch.setenv(source_health.COUNTS, str(int(on)))
    monkeypatch.setenv(intake.LOG, "1")
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    _collect(monkeypatch, tmp_path, lambda *a, **k: [], store=_store())
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[sources]")]
    assert len(lines) == on and all(line.startswith("[sources] list=private ") and "kept_copy=1" in line for line in lines)


def test_a_run_that_could_not_store_its_night_never_shows_the_counts_of_an_earlier_run(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv(source_health.COUNTS, "1")
    monkeypatch.setenv(intake.LOG, "1")
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    store = _store()
    _collect(monkeypatch, tmp_path, lambda *a, **k: [], store=store)
    save = store.save_calibration
    monkeypatch.setattr(store, "save_calibration",
                        lambda name, document: 1 / 0 if name == intake.LOG_DOCUMENT else save(name, document))
    capsys.readouterr()
    (tmp_path / "again").mkdir()
    _collect(monkeypatch, tmp_path / "again", lambda *a, **k: [], store=store)
    assert [line for line in capsys.readouterr().out.splitlines() if line.startswith("[sources]")] == [source_health.NOT_STORED]


# Nights without Instagram


@pytest.fixture
def alone(monkeypatch):
    """Two nights on feeds alone are allowed, and Instagram never answers."""
    for name, value in ((intake.LOG, "1"), (intake.FALLBACK, "1"), (intake.PRIVATE_ORBIT, "1"), (source_health.HEALTH, "1"),
                        (intake.FEEDS_ALONE, "2")):
        monkeypatch.setenv(name, value)
    codes = []
    monkeypatch.setattr(source_health.tell_owner, "__defaults__", (lambda **why: codes.append(why["code"]) or True,))
    return codes


def _silent_night(monkeypatch, tmp_path, store, nights=None, **options):
    """One night on which Instagram fails and no stored post of it is left: its health, or the refusal."""
    if nights is not None:
        store.save_calibration(intake.LOG_DOCUMENT, {"nights": nights})
    folder = tmp_path / str(len(list(tmp_path.iterdir())))
    folder.mkdir()
    return _collect(monkeypatch, folder, _raises(IngestionUnavailable("gone")), store=store, ig=None, **options)[1]


def test_the_edition_goes_on_from_the_feeds_alone_for_the_nights_allowed_and_then_asks(monkeypatch, tmp_path, alone):
    store = _store()
    before = {"2026-10-26": {"feeds_alone": 0}}
    assert _silent_night(monkeypatch, tmp_path, store, before)["publishable"] is True
    log = lambda: store.load_calibration(intake.LOG_DOCUMENT)
    assert log()["nights"]["2026-10-29"]["feeds_alone"] == 1 and alone == ["feeds-alone"]
    _silent_night(monkeypatch, tmp_path, store)  # the same night again is no second night
    assert log()["nights"]["2026-10-29"]["feeds_alone"] == 1 and alone == ["feeds-alone"]
    assert _silent_night(monkeypatch, tmp_path, store, {"2026-10-28": {"feeds_alone": 1}})["publishable"] is True
    alone.clear()
    for earlier in (2, 3, 9):  # it stays stopped, and one more night doesn't start the count anew
        with pytest.raises(IngestionUnavailable, match="coverage"):
            _silent_night(monkeypatch, tmp_path, store, {"2026-10-28": {"feeds_alone": earlier}})
        assert log()["nights"]["2026-10-29"]["feeds_alone"] == earlier + 1
    assert alone == ["feeds-alone-over"] * 3


def test_a_rehearsal_asks_instagram_for_nothing_and_goes_on_with_the_stored_posts(monkeypatch, tmp_path):
    asked = []
    options = dict(store=_store())
    for name, value in ((intake.FALLBACK, "1"), (intake.PRIVATE_ORBIT, "1"), (intake.STORED_POSTS, "1")):
        monkeypatch.setenv(name, value)
    for prefix, reads in (("staging_cloud_20300102084701_", 0), ("", 1)):
        monkeypatch.setenv("FIRESTORE_COLLECTION_PREFIX", prefix)
        folder = tmp_path / f"night{reads}"
        folder.mkdir()
        health = _collect(monkeypatch, folder, lambda *a, **k: asked.append(1) or [], **options)[1]
        assert len(asked) == reads and health["publishable"] is True
        assert health["instagram"] == ("empty" if reads else "unavailable")


def test_a_night_with_instagram_ends_the_count(monkeypatch, tmp_path, alone):
    store = _store()
    store.save_calibration(intake.LOG_DOCUMENT, {"nights": {"2026-10-28": {"feeds_alone": 2}}})
    _collect(monkeypatch, tmp_path, lambda *a, **k: [], store=store)  # it answers, and stored posts are left
    assert store.load_calibration(intake.LOG_DOCUMENT)["nights"]["2026-10-29"]["feeds_alone"] == 0 and alone == []


@pytest.mark.parametrize("setting, log, mail", [
    ("0", "1", "1"), ("", "1", "1"), ("-1", "1", "1"), ("many", "1", "1"), ("9" * 5000, "1", "1"), ("2", "0", "1"), ("2", "1", "0")])
def test_without_a_number_a_log_and_a_mail_the_edition_waits_for_instagram(monkeypatch, tmp_path, alone, setting, log, mail):
    monkeypatch.setenv(intake.FEEDS_ALONE, setting)
    monkeypatch.setenv(intake.LOG, log)
    monkeypatch.setenv(source_health.HEALTH, mail)
    with pytest.raises(IngestionUnavailable, match="coverage"):
        _silent_night(monkeypatch, tmp_path, _store())
    assert "feeds-alone" not in alone


def test_the_count_follows_the_newest_night_and_not_an_older_one(monkeypatch, tmp_path, alone):
    store = _store()
    with pytest.raises(IngestionUnavailable, match="coverage"):
        _silent_night(monkeypatch, tmp_path, store, {"2026-10-20": {"feeds_alone": 0}, "2026-10-28": {"feeds_alone": 2}})
    assert _silent_night(monkeypatch, tmp_path, store, {"2026-10-20": {"feeds_alone": 9}, "2026-10-28": {"feeds_alone": 0}})["publishable"]


@pytest.mark.parametrize("hours, counted", [(70, 0), (74, 1)])
def test_only_a_post_of_the_last_72_hours_keeps_a_failed_read_from_counting(monkeypatch, tmp_path, alone, hours, counted):
    fetched = (datetime(2026, 10, 29, 17, 30, tzinfo=timezone.utc) - timedelta(hours=hours)).isoformat()
    store = _store()
    store.save_calibration(intake.LOG_DOCUMENT, {"nights": {}})
    row = {**_live_fixture(monkeypatch, tmp_path).load_ingestion_cache()["ig"], "published_at": fetched, "fetched_at": fetched}
    (tmp_path / "night").mkdir()
    _collect(monkeypatch, tmp_path / "night", _raises(IngestionUnavailable("gone")), store=store, ig=row)
    assert store.load_calibration(intake.LOG_DOCUMENT)["nights"]["2026-10-29"]["feeds_alone"] == counted


def test_a_night_on_feeds_alone_goes_out_when_the_feeds_count_as_world_too(monkeypatch, tmp_path, alone):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    assert _silent_night(monkeypatch, tmp_path, _store())["publishable"] is True


def test_a_count_that_cannot_be_read_stops_the_night_and_is_not_begun_anew(monkeypatch, tmp_path, alone):
    store = _store()
    store.save_calibration(intake.LOG_DOCUMENT, {"nights": {"2026-10-28": {"feeds_alone": 1}}})
    monkeypatch.setattr(intake, "night_on_feeds_alone", lambda *a: 1 / 0)
    with pytest.raises(IngestionUnavailable, match="coverage"):
        _silent_night(monkeypatch, tmp_path, store)
    assert list(store.load_calibration(intake.LOG_DOCUMENT)["nights"]) == ["2026-10-28"]


def test_a_night_that_could_not_be_counted_does_not_go_out_on_feeds_alone(monkeypatch, tmp_path, alone):
    store = _store()
    save = store.save_calibration
    monkeypatch.setattr(store, "save_calibration",
                        lambda name, document: 1 / 0 if name == intake.LOG_DOCUMENT else save(name, document))
    with pytest.raises(IngestionUnavailable, match="coverage"):
        _silent_night(monkeypatch, tmp_path, store)


def test_too_few_feeds_still_stop_a_night_without_instagram(monkeypatch, tmp_path, alone):
    with pytest.raises(IngestionUnavailable, match="coverage"):
        _silent_night(monkeypatch, tmp_path, _store(), o1_source_0=None, o1_source_3=None)
