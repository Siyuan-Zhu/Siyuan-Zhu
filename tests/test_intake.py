"""Reading the chosen accounts: one failure does not stop the edition, and every change is off by default."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from scripts.export_public_release import public_orbit_roster
from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline, source_health
from src.zeitgeist import collectors, intake
from src.zeitgeist.collectors import IngestionUnavailable
from src.zeitgeist.orbit_roster import advance_roster_after_batch, select_instagram_batch
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_ingestion_release_safety import ApprovedGuard
from tests.test_instagram_partial_results import _missing, _post
from tests.test_pipeline_launch_acceptance import _live_fixture

CHOSEN = [f"chosen_{i}" for i in range(27)]
BAD_RECORDS = {
    "error on one profile": {"error": "blocked", "username": "asked_b"},
    "an account nobody asked for": _post("stranger", "x1"),
    "not a record": "broken",
    "a bad post inside a profile": {"username": "asked_b", "latestPosts": [{"error": "gone"}]},
    "an unknown profile": {"username": "stranger", "latestPosts": []},
}


@pytest.fixture(autouse=True)
def _switches_unset(monkeypatch):
    for name in intake.SWITCHES:
        monkeypatch.delenv(name, raising=False)


def _fetch(monkeypatch, rows, handles=("asked_a", "asked_b"), guard=None, **options):
    sent = []

    class Client:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def post(self, url, **request):
            sent.append(request)
            return collectors.httpx.Response(200, json=rows, request=collectors.httpx.Request("POST", url))

    monkeypatch.setattr(collectors.httpx, "Client", Client)
    items = collectors.fetch_instagram_batch(
        list(handles), "not-a-real-token", spend_guard=guard or ApprovedGuard(), actor_build="0.0.648", **options)
    return items, sent


# One bad record


@pytest.mark.parametrize("bad", BAD_RECORDS.values(), ids=BAD_RECORDS)
def test_a_bad_record_stops_the_batch_by_default(monkeypatch, bad):
    with pytest.raises(IngestionUnavailable):
        _fetch(monkeypatch, [_post("asked_a", "a1"), bad])


@pytest.mark.parametrize("bad", BAD_RECORDS.values(), ids=BAD_RECORDS)
def test_a_bad_record_is_skipped_and_counted_when_asked(monkeypatch, bad):
    health = {}
    items, _ = _fetch(monkeypatch, [_post("asked_a", "a1"), bad], skip_bad_records=True, health=health)
    assert [item["source_id"] for item in items] == ["o3_ig_asked_a"]
    assert health["instagram_skipped_record_count"] == 1 and health["instagram_degraded"] is True


@pytest.mark.parametrize("rows", [["broken", {"error": "blocked"}], [_post("asked_a", "a1"), "broken", "broken"]])
def test_a_batch_of_mostly_bad_records_is_a_failure_not_a_quiet_night(monkeypatch, rows):
    with pytest.raises(IngestionUnavailable):
        _fetch(monkeypatch, rows, skip_bad_records=True)


def test_two_bad_posts_in_one_profile_do_not_outweigh_three_good_ones(monkeypatch):
    good = {"username": "asked_a", "latestPosts": [_post("asked_a", code) for code in ("a1", "a2", "a3")]}
    bad = {"username": "asked_b", "latestPosts": ["broken", "broken"]}
    items, _ = _fetch(monkeypatch, [good, bad], skip_bad_records=True)
    assert len(items) == 3


def test_a_tagged_name_stays_in_the_text_by_default_and_is_left_out_when_asked(monkeypatch):
    rows = [_post("asked_a", "a1", caption="Bread with @someone.else today")]
    (today,), _ = _fetch(monkeypatch, rows)
    (private,), _ = _fetch(monkeypatch, rows, keep_tagged_names=False)
    assert "someone.else" in today["summary"]
    assert not any("someone" in str(private[key]) for key in ("title", "summary", "caption"))
    assert private["mentioned_handles"] == today["mentioned_handles"] == ["someone.else"]


def test_a_provider_message_never_puts_an_account_name_in_the_public_log(monkeypatch, caplog):
    def refuse(url, **_):
        raise collectors.httpx.HTTPStatusError("bad", request=collectors.httpx.Request("POST", url),
                                               response=collectors.httpx.Response(400, json={"error": {"message": "bad name Asked_A"}}))

    class Guard(ApprovedGuard):
        def call(self, *_):
            refuse("https://api.apify.com")

    with caplog.at_level(logging.WARNING), pytest.raises(IngestionUnavailable):
        _fetch(monkeypatch, [], guard=Guard())
    assert "bad name [account]" in caplog.text and "asked_a" not in caplog.text.lower()


def test_a_build_is_not_marked_good_after_a_bad_record(monkeypatch):
    marked = []

    class Guard(ApprovedGuard):
        def record_apify_last_good_build(self, *evidence):
            marked.append(evidence)

    monkeypatch.setattr("src.zeitgeist.provider_lifecycle.begin_lifecycle",
                        lambda *_, **__: SimpleNamespace(reservation_id="r1"))
    for rows in ([_post("asked_a", "a1")], [_post("asked_a", "a1"), "broken"]):
        monkeypatch.setattr("src.zeitgeist.provider_lifecycle.fetch_apify_lifecycle", lambda *_, rows=rows: rows)
        _fetch(monkeypatch, rows, guard=Guard(), skip_bad_records=True)
    assert len(marked) == 1


def test_failed_accounts_are_named_and_quiet_ones_are_not(monkeypatch):
    failed = set()
    quiet = {**_missing("asked_c"), "error": "no_items"}
    _fetch(monkeypatch, [_post("asked_a", "a1"), _missing("asked_b"), quiet],
           handles=("asked_a", "asked_b", "asked_c"), skip_bad_records=True, failed_out=failed)
    assert failed == {"asked_b"}


def test_the_request_is_unchanged_by_default_and_follows_the_new_limits_when_given(monkeypatch):
    _, today = _fetch(monkeypatch, [], handles=CHOSEN)
    assert len(today[0]["json"]["username"]) == 20
    assert (today[0]["json"]["resultsLimit"], today[0]["json"]["onlyPostsNewerThan"]) == (5, "14 days")
    _, new = _fetch(monkeypatch, [], handles=CHOSEN, max_posts_per_handle=3, newer_than="3 days")
    assert new[0]["json"]["username"] == today[0]["json"]["username"]
    assert (new[0]["json"]["resultsLimit"], new[0]["json"]["onlyPostsNewerThan"]) == (3, "3 days")


class RefusingGuard:
    def call(self, *_):
        raise SpendBlocked("Call would exceed approved monthly cash ceiling")


class BlockedAfterSending:
    def call(self, provider, operation, maximum, fn):
        fn()
        raise SpendBlocked("Settlement failed")


@pytest.mark.parametrize("guard, skip, expected", [
    (RefusingGuard(), True, True), (RefusingGuard(), False, False), (BlockedAfterSending(), True, False)])
def test_a_refusal_is_marked_only_when_nothing_was_sent(monkeypatch, guard, skip, expected):
    with pytest.raises(SpendBlocked) as error:
        _fetch(monkeypatch, [], guard=guard, skip_bad_records=skip)
    assert getattr(error.value, "refused_before_dispatch", False) is expected


@pytest.mark.parametrize("step, expected", [("begin_lifecycle", True), ("fetch_apify_lifecycle", False)])
def test_the_production_spend_path_marks_a_refusal_the_same_way(monkeypatch, step, expected):
    def refuse(*_, **__):
        raise SpendBlocked("Call would exceed approved monthly cash ceiling")

    monkeypatch.setattr("src.zeitgeist.provider_lifecycle.begin_lifecycle", lambda *_, **__: SimpleNamespace())
    monkeypatch.setattr("src.zeitgeist.provider_lifecycle." + step, refuse)
    with pytest.raises(SpendBlocked) as error:
        _fetch(monkeypatch, [], skip_bad_records=True)
    assert getattr(error.value, "refused_before_dispatch", False) is expected


# The whole batch


def _refusal(before_dispatch):
    error = SpendBlocked("Call would exceed approved monthly cash ceiling")
    error.refused_before_dispatch = before_dispatch
    return error


def _collect(monkeypatch, tmp_path, fetch, store=None, saved=None, feeds=(), fetch_feeds=None, **rows):
    fixture = _live_fixture(monkeypatch, tmp_path)
    cached = {**fixture.load_ingestion_cache(), **rows}
    store = store or fixture
    store.load_ingestion_cache = lambda **_: {key: dict(row) for key, row in cached.items() if row}
    store.save_ingestion_cache_day = lambda _, rows: None if saved is None else saved.update(rows)
    if feeds or fetch_feeds:
        monkeypatch.setattr(pipeline, "fetch_all_curated_feeds", fetch_feeds or (lambda *a, **k: list(feeds)))
    if fetch is not None:
        monkeypatch.setattr(pipeline, "fetch_instagram_batch", fetch)
    health = {}
    return pipeline.collect_96h_signals(tmp_path, store=store, live_collect=True, health=health), health


def _raises(error):
    def fetch(*_, **__):
        raise error
    return fetch


FAILURES = {"outage": IngestionUnavailable("down"), "refused hold": _refusal(True)}


@pytest.mark.parametrize("error", FAILURES.values(), ids=FAILURES)
def test_a_failed_batch_stops_the_edition_by_default(monkeypatch, tmp_path, error):
    with pytest.raises((IngestionUnavailable, SpendBlocked)):
        _collect(monkeypatch, tmp_path, _raises(error))


@pytest.mark.parametrize("error", FAILURES.values(), ids=FAILURES)
def test_a_failed_batch_uses_the_stored_posts(monkeypatch, tmp_path, error):
    monkeypatch.setenv(intake.FALLBACK, "1")
    items, health = _collect(monkeypatch, tmp_path, _raises(error))
    assert "o3_ig_demo" in {item.source_id for item in items}
    assert health["publishable"] is True
    assert health["instagram"] == "unavailable" and health["apify_batch_succeeded"] is False


def test_without_a_recent_stored_post_the_edition_still_waits(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.FALLBACK, "1")
    with pytest.raises(IngestionUnavailable, match="diverse"):
        _collect(monkeypatch, tmp_path, _raises(IngestionUnavailable("down")), ig=None)


def test_a_block_after_the_request_was_sent_still_stops_the_run(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.FALLBACK, "1")
    with pytest.raises(SpendBlocked):
        _collect(monkeypatch, tmp_path, _raises(_refusal(False)))


# The private list


def _store(handles=CHOSEN, blocklist=(), found=()):
    store = InMemoryStateStore()
    if handles is not None:
        store.save_calibration("orbit_accounts", {"handles": list(handles), "blocklist": list(blocklist)})
    store.save_orbit_roster({"handles": {name: {"handle": name, "vitality_score": .5} for name in found},
                             "curated_o3_cursor": 0})
    return store


def _recorder(calls, answer=lambda handles: []):
    def fetch(handles, **options):
        calls.append((list(handles), options))
        return answer(handles)
    return fetch


def test_twenty_chosen_accounts_are_read_and_no_found_one_takes_their_place(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    calls = []
    _collect(monkeypatch, tmp_path, _recorder(calls), _store(found=["found_1"]))
    (handles, options), = calls
    assert handles == CHOSEN[:20]
    assert (options["max_posts_per_handle"], options["newer_than"]) == (3, "3 days")
    assert set(options["tier_map"][name] for name in CHOSEN) == {"O3"}


def test_no_chosen_account_waits_two_nights():
    roster, nights = {"curated_o3_cursor": 5}, []
    for day in range(1, 29):
        nights.append(set(select_instagram_batch(roster, CHOSEN, chosen_limit=intake.ACCOUNTS_A_NIGHT)))
        roster = advance_roster_after_batch(roster, {}, datetime(2026, 12, day, tzinfo=timezone.utc),
                                            apify_batch_succeeded=True, curated_handles=CHOSEN)
    assert all(len(night) == 20 for night in nights)
    assert all(tonight | tomorrow == set(CHOSEN) for tonight, tomorrow in zip(nights, nights[1:]))


def test_found_accounts_fill_the_places_a_short_list_leaves(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    calls, found = [], [f"found_{i}" for i in range(9)]
    _collect(monkeypatch, tmp_path, _recorder(calls),
             _store(CHOSEN[:16], blocklist=["Found_0", "p"], found=found))
    assert calls[0][0] == CHOSEN[:16] + found[1:5]


def test_the_default_selection_is_unchanged():
    roster = {"handles": {f"found_{i}": {"vitality_score": .5} for i in range(9)}, "curated_o3_cursor": 8}
    assert select_instagram_batch(roster, CHOSEN[:12]) == (
        CHOSEN[8:12] + CHOSEN[:4] + [f"found_{i}" for i in range(8)])


def test_with_the_switch_off_the_private_list_is_not_even_read(monkeypatch, tmp_path):
    calls, store = [], _store()
    store.load_calibration = lambda name: pytest.fail("read with the switch off")
    _collect(monkeypatch, tmp_path, _recorder(calls), store)
    (handles, options), = calls
    assert handles == ["demo"] and set(options) == {"apify_token", "tier_map", "health"}


@pytest.mark.parametrize("document", [None, [], {"handles": []}, {"handles": ["fine", "not a name!"]},
                                      {"handles": "chosen_1"}, {"handles": ["fine"], "blocklist": "x"}])
def test_a_missing_or_damaged_list_uses_the_public_one_and_still_publishes_no_name(monkeypatch, tmp_path, caplog, document):
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    calls, store = [], _store(handles=None, found=["found_1"])
    store.load_calibration = lambda name: document
    posted = {"url": "https://www.instagram.com/p/z1", "title": "t", "source_id": "o3_ig_demo", "bucket": "ORBIT",
              "tier": "O3", "origin": "curated_O1_O3", "mentioned_handles": ["chosen_5"],
              "published_at": "2026-10-29T17:00:00Z", "fetched_at": "2026-10-29T17:00:00Z"}
    _collect(monkeypatch, tmp_path, _recorder(calls, lambda handles: [posted]), store)
    assert calls[0][0] == ["demo"] and "newer_than" not in calls[0][1]
    assert set(store.load_orbit_roster()["handles"]) == {"found_1"}  # chosen_5 is not taken for a found account
    assert public_orbit_roster(store.load_orbit_roster())["handles"] == {}
    assert "fine" not in caplog.text


def _damaged(nights):
    """A store whose account list holds a typing mistake, and whose private log holds these nights."""
    store = _store(handles=["fine", "not a name!"], found=["found_1"])
    store.save_calibration("intake_log", {"schema_version": 1, "nights": nights})
    return store


def test_a_damaged_list_is_replaced_by_the_one_of_the_last_clean_night(monkeypatch, tmp_path, caplog):
    clean = lambda *names: {"list": "private", "accounts": {name: "read" for name in names}}
    store, calls = _damaged({"2026-10-25": clean("older"), "2026-10-26": clean("kept_a", "kept_b"),
                             "2026-10-27": {**clean("demo"), "list": "public-after-failure"},
                             "2026-10-28": {**clean("older"), "list": "copy of 2026-10-25"}}), []
    _logged(monkeypatch, tmp_path, _recorder(calls), store)
    (handles, options), = calls
    assert handles[:2] == ["kept_a", "kept_b"] and not {"older", "demo", "fine"} & set(handles)
    assert (options["max_posts_per_handle"], options["newer_than"]) == (3, "3 days")
    night = store.load_calibration("intake_log")["nights"]["2026-10-29"]
    assert night["list"] == "copy of 2026-10-26" and set(night["accounts"]) == {"kept_a", "kept_b"}
    assert "kept_a" not in caplog.text


@pytest.mark.parametrize("nights", [{}, {"2026-10-28": {"list": "copy of 2026-10-20", "accounts": {"kept_a": "read"}}},
                                    {"2026-10-28": {"list": "private", "accounts": {}}},
                                    {"2026-10-28": {"list": "private", "accounts": {"not a name!": "read"}}}])
def test_without_a_clean_night_in_the_log_the_public_list_is_used(monkeypatch, tmp_path, nights):
    store, calls = _damaged(nights), []
    _logged(monkeypatch, tmp_path, _recorder(calls), store)
    assert calls[0][0][0] == "demo"
    assert store.load_calibration("intake_log")["nights"]["2026-10-29"]["list"] == "public-after-failure"


@pytest.mark.parametrize("handles, log, recorded", [
    (["kept_a"], {}, {"found_1", "friend"}),
    (["kept_a", "not a name!"], {"2026-10-28": {"list": "private", "accounts": {"kept_a": "read"}}}, {"found_1"}),
    (["kept_a", "not a name!"], {}, {"found_1"})])
def test_no_found_account_is_recorded_while_the_private_block_list_is_unknown(
        monkeypatch, tmp_path, handles, log, recorded):
    """Nobody can tell then whether the owner blocked a mentioned account."""
    store, calls = _store(handles, blocklist=["secretly_blocked"], found=["found_1"]), []
    store.save_calibration("intake_log", {"schema_version": 1, "nights": log})
    names = ["friend", "secretly_blocked"]
    post = {"url": "https://www.instagram.com/p/z1", "title": "A walk with " + " and ".join(f"@{name}" for name in names),
            "summary": "", "mentioned_handles": names, "source_id": "o3_ig_kept_a", "bucket": "ORBIT", "tier": "O3",
            "origin": "curated_O1_O3", "published_at": "2026-10-29T17:00:00Z", "fetched_at": "2026-10-29T17:00:00Z"}

    def fetch(asked, health, **_):
        calls.append(asked)
        health["apify_batch_succeeded"] = True
        return [post]

    _logged(monkeypatch, tmp_path, fetch, store)
    assert set(store.load_orbit_roster()["handles"]) == recorded
    assert ("found_1" in calls[0]) is ("friend" in recorded)  # and none is asked


@pytest.mark.parametrize("private", ["0", "1"])
def test_without_a_public_list_an_unread_private_one_asks_nobody_and_the_owner_is_told(monkeypatch, tmp_path, private):
    store, calls, codes = _store(handles=None, found=["found_1"]), [], []
    if private == "0":  # a list kept from an earlier night is private too, and is not used with the switch off
        store.save_calibration("intake_log", {"nights": {"2026-10-28": {"list": "private", "accounts": {"kept_a": "read"}}}})
    for name, value in ((intake.PRIVATE_ORBIT, private), (intake.FALLBACK, "1"), (intake.LOG, "1"), (source_health.HEALTH, "1")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(pipeline, "load_orbit_config", lambda path: {
        **json.loads(path.read_text()), "curated_o3_instagram_handles": []})
    monkeypatch.setattr(source_health.tell_owner, "__defaults__", (lambda **why: codes.append(why["code"]) or True,))
    _, health = _collect(monkeypatch, tmp_path, _recorder(calls), store)
    assert calls == [] and health["publishable"] is True
    assert store.load_calibration("intake_log")["nights"]["2026-10-29"]["list"] == "public-after-failure"
    assert codes == ["account-list-unreadable"]


def test_a_second_run_with_a_damaged_list_keeps_that_days_clean_one(monkeypatch, tmp_path):
    store = _damaged({"2026-10-28": {"list": "private", "accounts": {"older": "read"}},
                      "2026-10-29": {"list": "private", "accounts": {"kept_a": "read"}}})
    for run in ("second", "third"):
        (tmp_path / run).mkdir()
        _logged(monkeypatch, tmp_path / run, _recorder([]), store)
        assert intake.last_good_accounts(store) == ("2026-10-29", ["kept_a"])
    # The later run is the one in the log, so the owner hears of the damage; saying so keeps the list.
    assert store.load_calibration("intake_log")["nights"]["2026-10-29"]["list"] == "copy of 2026-10-29"
    monkeypatch.setenv(source_health.HEALTH, "1")
    sent = []
    assert source_health.tell_owner(store, lambda **what: sent.append(what["code"]) or True)
    assert sent == ["account-list-unreadable"] and intake.last_good_accounts(store) == ("2026-10-29", ["kept_a"])


@pytest.mark.parametrize("saved", [{"date": "2026-10-28"}, {"date": "2026-10-28", "accounts": []}, {"accounts": ["x"]}, "x",
                                   {"date": "2026-10-28", "accounts": ["not a name!"]}, {"date": "2026-10-01", "accounts": ["older"]}])
def test_a_damaged_or_older_kept_list_gives_way_to_the_newest_clean_night(monkeypatch, tmp_path, saved):
    store = _damaged({"2026-10-27": {"list": "private", "accounts": {"kept_a": "read"}}})
    store.save_calibration("intake_log", {**store.load_calibration("intake_log"), "last_good": saved})
    _logged(monkeypatch, tmp_path, _recorder([]), store)
    assert store.load_calibration("intake_log")["nights"]["2026-10-29"]["list"] == "copy of 2026-10-27"
    assert store.load_calibration("intake_log")["last_good"] == {"date": "2026-10-27", "accounts": ["kept_a"]}


def test_a_damaged_kept_list_alone_leads_to_the_public_one_and_the_night_is_still_logged(monkeypatch, tmp_path):
    store = _damaged({})
    store.save_calibration("intake_log", {"nights": {}, "last_good": {"date": "2026-10-28", "accounts": []}})
    _logged(monkeypatch, tmp_path, _recorder([]), store)
    assert _night(store)["list"] == "public-after-failure"


def test_a_list_read_again_replaces_the_kept_one(monkeypatch, tmp_path):
    store = _store(["new_a"])
    store.save_calibration("intake_log", {"nights": {}, "last_good": {"date": "2026-10-01", "accounts": ["older"]}})
    assert intake.last_good_accounts(store) == ("2026-10-01", ["older"])
    _logged(monkeypatch, tmp_path, _recorder([]), store)
    assert intake.last_good_accounts(store) == ("2026-10-29", ["new_a"])


def test_a_chosen_account_that_is_also_blocked_never_reaches_the_copy(monkeypatch, tmp_path):
    store = _logged(monkeypatch, tmp_path, _recorder([]), _store(["kept_a", "kept_b"], blocklist=["kept_b"]))
    assert intake.last_good_accounts(store) == ("2026-10-29", ["kept_a"])


def test_found_names_stay_private_after_the_switch_goes_off_again(monkeypatch, tmp_path):
    store = _store(found=["found_1"])
    assert set(public_orbit_roster(store.load_orbit_roster())["handles"]) == {"found_1"}
    for value in ("1", "0"):
        monkeypatch.setenv(intake.PRIVATE_ORBIT, value)
        (tmp_path / value).mkdir()
        _collect(monkeypatch, tmp_path / value, _recorder([]), store)
        roster = store.load_orbit_roster()
        assert set(roster["handles"]) == {"found_1"} and public_orbit_roster(roster)["handles"] == {}


# Announcements


ANNOUNCEMENTS = ["Join us by the pond, kites go up at 3:20PM", "You're invited to our winter tea",
                 "The puppet film opens in theaters April 2", "Tickets are now on sale", "v2.8.0", "package==1.3.2"]
STATEMENTS = ["I keep thinking about how a room goes silent before anyone says the hard thing",
              "Version control taught me patience", "We lost a friend this week and cooked for each other",
              "The service was quiet, and nobody left", "The service at the hospice was the quietest hour of my week",
              "Wrote about grief and bread. Full essay, link in bio", "Doors open when we stop keeping score",
              "Why 2.0 is never the second draft"]


@pytest.mark.parametrize("text", ANNOUNCEMENTS)
def test_an_announcement_is_known_by_its_words(text):
    assert intake.announces({"title": text, "summary": ""})


@pytest.mark.parametrize("text", STATEMENTS)
def test_a_statement_is_not_an_announcement(text):
    assert not intake.announces(SimpleNamespace(title=text, summary=text))


def _group(name, *titles):
    return SimpleNamespace(cluster_id=name, items=[{"title": title, "summary": ""} for title in titles])


def _order(*groups):
    return "".join(group.cluster_id for group in intake.yield_first_place(list(groups)))


def test_an_announcement_gives_up_first_place_only():
    news = [_group(name, *ANNOUNCEMENTS[:2]) for name in "ab"]
    said = [_group(name, *STATEMENTS[:2]) for name in "cd"]
    assert _order(news[0], news[1], said[0], said[1]) == "cabd"
    assert _order(said[0], news[0], said[1]) == "cad"
    assert _order(*news) == "ab" and _order() == ""
    assert _order(*[_group(name, *ANNOUNCEMENTS) for name in "abcde"], said[0]) == "abcdec"


def test_a_theme_that_is_half_announcement_keeps_its_place():
    assert _order(_group("a", ANNOUNCEMENTS[0], STATEMENTS[0]), _group("b", STATEMENTS[1])) == "ab"


def test_the_ranking_uses_the_rule_only_with_its_switch(monkeypatch):
    from tests.test_interim_grouping import _world
    from src.zeitgeist.methodology import cluster_and_score

    def ids():
        return [cluster.cluster_id for cluster in cluster_and_score(_world(), now_utc="2026-11-22T12:00:00Z")]

    before = ids()
    lead = {item.url_hash for item in cluster_and_score(_world(), now_utc="2026-11-22T12:00:00Z")[0].items}
    monkeypatch.setattr(intake, "announces", lambda item: item.url_hash in lead)
    assert ids() == before
    monkeypatch.setenv(intake.ANNOUNCEMENT_YIELDS, "1")
    assert ids() == [before[1], before[0], *before[2:]]


# The log


def _night(store):
    (night,) = store.load_calibration("intake_log")["nights"].values()
    return night


def _logged(monkeypatch, tmp_path, fetch, store=None, **rows):
    for name in (intake.FALLBACK, intake.PRIVATE_ORBIT, intake.LOG):
        monkeypatch.setenv(name, "1")
    store = store or _store(handles=["asked_a", "asked_b", "asked_c"])
    _collect(monkeypatch, tmp_path, fetch, store, **rows)
    return store


def test_the_log_says_what_was_heard(monkeypatch, tmp_path):
    def fetch(handles, failed_out, **_):
        failed_out.add("asked_b")
        return [{"url": "https://www.instagram.com/p/z1", "title": "t", "source_id": "o3_ig_asked_a", "bucket": "ORBIT",
                 "tier": "O3", "published_at": "2026-10-29T17:00:00Z", "fetched_at": "2026-10-29T17:00:00Z"}]

    night = _night(_logged(monkeypatch, tmp_path, fetch))
    assert night["accounts"] == {"asked_a": "read", "asked_b": "failed", "asked_c": "empty"}
    assert (night["instagram"], night["reason"], night["list"]) == ("live", None, "private")
    assert (night["orbit"], night["world"]) == (8, 6)
    assert night["groups"] == {"M1": 2, "M2": 2, "M3": 2, "O1": 2, "O2": 2, "O3": 4}
    assert night["silent"] == [] and night["skipped_records"] == 0


def test_the_log_gives_the_reason_for_a_failed_batch_even_when_no_edition_follows(monkeypatch, tmp_path):
    store = _store(handles=["asked_a"])
    with pytest.raises(IngestionUnavailable):
        _logged(monkeypatch, tmp_path, _raises(_refusal(True)), store, ig=None)
    night = _night(store)
    assert night["instagram"] == "unavailable" and "cash ceiling" in night["reason"]
    assert night["accounts"] == {"asked_a": "not-read"}


def test_an_account_is_silent_after_fourteen_logged_nights_without_a_post(monkeypatch, tmp_path):
    store = _store(handles=["asked_a", "asked_b"])
    nights = {f"2026-10-{day:02d}": {"accounts": {"asked_a": "empty"}} for day in range(15, 29)}
    store.save_calibration("intake_log", {"schema_version": 1, "nights": nights})
    _logged(monkeypatch, tmp_path, _recorder([]), store)
    assert store.load_calibration("intake_log")["nights"]["2026-10-29"]["silent"] == ["asked_a"]


def test_the_log_keeps_sixty_nights(monkeypatch, tmp_path):
    store = _store(handles=["asked_a"])
    nights = {f"2026-{month:02d}-{day:02d}": {} for month in (7, 8, 9) for day in range(1, 29)}
    store.save_calibration("intake_log", {"schema_version": 1, "nights": nights})
    _logged(monkeypatch, tmp_path, _recorder([]), store)
    kept = store.load_calibration("intake_log")["nights"]
    assert len(kept) == 60 and max(kept) == "2026-10-29" and "2026-07-01" not in kept


def test_the_last_clean_list_outlives_the_sixty_nights(monkeypatch, tmp_path):
    copies = {f"2026-{month:02d}-{day:02d}": {"list": "copy of 2026-06-30"} for month in (7, 8, 9) for day in range(1, 29)}
    store = _damaged({"2026-06-29": {"list": "private", "accounts": {"older": "read"}},
                      "2026-06-30": {"list": "private", "accounts": {"kept_a": "read"}}, **copies})
    _logged(monkeypatch, tmp_path, _recorder([]), store)
    kept = store.load_calibration("intake_log")["nights"]
    assert len(kept) == 60 and "2026-06-30" not in kept
    assert intake.last_good_accounts(store) == ("2026-06-30", ["kept_a"])


def test_a_log_that_cannot_be_written_never_stops_the_edition(monkeypatch, tmp_path, caplog):
    store = _store(handles=["asked_a"])
    store.save_calibration = _raises(RuntimeError("asked_a is private"))
    with caplog.at_level(logging.WARNING):
        _logged(monkeypatch, tmp_path, _recorder([]), store)
    assert "RuntimeError" in caplog.text and "asked_a" not in caplog.text


def test_the_log_names_failed_accounts_without_the_fallback_switch(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    monkeypatch.setenv(intake.LOG, "1")
    store = _store(handles=["asked_a"])
    _collect(monkeypatch, tmp_path, lambda handles, failed_out, **_: failed_out.add("asked_a") or [], store)
    assert _night(store)["accounts"] == {"asked_a": "failed"}


def test_the_reason_for_a_failed_batch_is_kept_even_without_the_log_switch(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.FALLBACK, "1")
    store = _store()
    _collect(monkeypatch, tmp_path, _raises(IngestionUnavailable("down")), store)
    assert "down" in _night(store)["reason"]


def test_no_log_is_written_with_the_switch_off(monkeypatch, tmp_path):
    store = _store()
    _collect(monkeypatch, tmp_path, _recorder([]), store)
    assert store.load_calibration("intake_log") is None


def test_the_private_documents_are_ignored_by_git_and_the_switches_are_recorded():
    from pathlib import Path
    from src.zeitgeist.run_record import SWITCH_NAMES
    ignored = (Path(__file__).resolve().parents[1] / ".gitignore").read_text().splitlines()
    assert {"data/orbit_accounts.json", "data/intake_log.json"} <= set(ignored)
    assert set(intake.SWITCHES) <= set(SWITCH_NAMES)
