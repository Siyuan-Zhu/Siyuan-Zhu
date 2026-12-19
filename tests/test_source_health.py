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
from tests.test_intake import _collect, _store

ROOT = Path(report.__file__).resolve().parents[1]
NOW = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
FEEDS = [{"id": "writer", "url": "https://writer.test/feed", "tier": "O1", "bucket": "ORBIT", "origin": "curated_O1_O3"},
         {"id": "paper", "url": "https://paper.test/feed", "tier": "M2", "bucket": "MACRO", "origin": "curated_M1_M3"}]


@pytest.fixture(autouse=True)
def _switches_unset(monkeypatch):
    for name in (*intake.SWITCHES, source_health.HEALTH):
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


@pytest.mark.parametrize("code", ["sources-failing", "account-list-unreadable"])
def test_the_email_text_is_fixed_and_known_to_the_alert(code):
    from src.zeitgeist.owner_reasons import REASONS, resolve
    assert resolve(stage="sources", code=code) == (code, REASONS[code])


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
