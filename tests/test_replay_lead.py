"""The free replay: which theme would have led if one that mostly announces something gave way. Invented posts only."""

from __future__ import annotations

import logging
import re
import sys
from datetime import datetime

import pytest

from scripts import replay_lead as rl
from src.state_store import InMemoryStateStore
from src.zeitgeist import evidence_archive

PLAIN, SERVICE = "An invented note about the kiln", "Join us on Sunday at 10 am"


def _night(store, day, leads, *, shown=None, chosen=1, archived=True):
    """One night of five themes with two posts each; `leads` says for each theme how many of its posts announce something."""
    run_id = f"daily_run:{day}:77:1"
    written = f"{day}T06:00:00+00:00"
    store.save_run_record(run_id, {"kind": "daily_run", "date": day, "run_id": run_id, "written_at": written, "chosen_rank": chosen})
    if not archived:
        return
    rows, groups = [], []
    for rank, announcing in enumerate(leads, 1):
        hashes = [f"{day}-{rank}-{n}" for n in range(2)]
        rows += [{"url_hash": key, "title": SERVICE if n < announcing else PLAIN, "summary": "secret words"} for n, key in enumerate(hashes)]
        groups.append({"rank": rank, "cluster_id": f"secret{rank}", "item_hashes": hashes})
    evidence_archive.write_archive(store, evidence_archive.archive_documents(
        date_iso=day, run_id=run_id, now_utc=datetime.fromisoformat(written), parts={"groups": groups[::-1], "intake_rows": rows},
        extra={} if shown is None else {"shown_ranks": list(shown)}))


def _lines(capsys, store, monkeypatch, nights="14"):
    monkeypatch.setattr(rl, "_store", lambda: store)
    code = rl.main(["--nights", nights])
    return code, capsys.readouterr().out.splitlines()


def test_a_first_theme_that_mostly_announces_gives_way_to_the_next_that_does_not(capsys, monkeypatch):
    store = InMemoryStateStore()
    _night(store, "2026-12-01", (2, 2, 0, 0, 0), chosen=1)
    _night(store, "2026-12-02", (1, 0, 0, 0, 0), chosen=2)
    code, lines = _lines(capsys, store, monkeypatch)
    assert code == 0 and lines == [
        "[replay_lead] 2026-12-02 announces=no,no,no,no,no lead=1 would_lead=1 changed=no word_from=2",
        "[replay_lead] 2026-12-01 announces=yes,yes,no,no,no lead=1 would_lead=3 changed=yes word_from=1",
        "[replay_lead] nights=2 replayed=2 changed=1",
    ]


def test_a_night_on_which_all_five_announce_keeps_its_lead(capsys, monkeypatch):
    store = InMemoryStateStore()
    _night(store, "2026-12-01", (2, 2, 2, 2, 2))
    assert "would_lead=1 changed=no" in _lines(capsys, store, monkeypatch)[1][0]


@pytest.mark.parametrize("leads, would, changed", [
    ((0, 2, 0, 0, 0, 0, 0), 2, "no"),   # this rule looks at the first of all themes, and that one is only absent from what is shown
    ((2, 0, 0, 0, 0, 0, 0), 2, "no"),
    ((2, 2, 0, 0, 0, 0, 0), 3, "yes"),
    ((2, 2, 2, 0, 0, 0, 0), 2, "no"),   # rank 4 would be put first and is then taken out again
])
def test_a_theme_that_the_rule_for_returning_leads_took_out_does_not_come_back(capsys, monkeypatch, leads, would, changed):
    # Ranks 1 and 4 were taken out that night, so it led with 2. In the nightly run that rule comes after this one.
    store = InMemoryStateStore()
    _night(store, "2026-12-01", leads, shown=(2, 3, 5, 6, 7))
    assert f" lead=2 would_lead={would} changed={changed} " in _lines(capsys, store, monkeypatch)[1][0]


@pytest.mark.parametrize("chosen, rank", [(1, 2), (3, 5), (5, 7), (6, "unknown"), (None, "unknown")])
def test_the_rank_of_the_word_is_counted_like_the_others(capsys, monkeypatch, chosen, rank):
    # The run record counts the themes after the rule for returning leads has taken some out, the archive counts all of them.
    store = InMemoryStateStore()
    _night(store, "2026-12-01", (0,) * 7, shown=(2, 3, 5, 6, 7), chosen=chosen)
    assert _lines(capsys, store, monkeypatch)[1][0].endswith(f" word_from={rank}")


def test_a_night_without_an_archive_says_so_and_only_the_asked_number_of_nights_is_read(capsys, monkeypatch):
    store = InMemoryStateStore()
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        _night(store, day, (2, 0, 0, 0, 0), archived=day != "2026-12-03")
    _, lines = _lines(capsys, store, monkeypatch, "2")
    assert lines[0] == "[replay_lead] 2026-12-03 no_archive" and lines[-1] == "[replay_lead] nights=2 replayed=1 changed=1"
    assert len(lines) == 3


@pytest.mark.parametrize("nights", ["0", "61", "all", "-3", ""])
def test_another_number_of_nights_is_refused_before_the_store_is_opened(capsys, monkeypatch, nights):
    monkeypatch.setattr(rl, "_store", lambda: pytest.fail("opened"))
    assert rl.main([f"--nights={nights}"]) == 2 and capsys.readouterr().out == "[replay_lead] refused\n"


def test_it_writes_nothing_and_prints_dates_numbers_and_fixed_words_only(capsys, monkeypatch):
    store = InMemoryStateStore()
    _night(store, "2026-12-01", (2, 0, 0, 0, 0))
    for name in [name for name in dir(store) if name.startswith(("save_", "delete_", "create_", "update_", "put_"))]:
        monkeypatch.setattr(store, name, lambda *a, **k: pytest.fail("a write"))
    _, lines = _lines(capsys, store, monkeypatch)
    allowed = re.compile(r"\[replay_lead\] (\d{4}-\d\d-\d\d (no_archive|unreadable|announces=(yes|no)(,(yes|no)){0,4} lead=\d+ would_lead=\d+ "
                         r"changed=(yes|no) word_from=(\d+|unknown))|nights=\d+ replayed=\d+ changed=\d+)")
    assert lines and all(allowed.fullmatch(line) for line in lines)


def test_what_the_store_prints_or_logs_stays_out_of_the_public_log(capsys, monkeypatch):
    class Talks(InMemoryStateStore):
        def load_evidence_archive_doc(self, doc_id):
            print("private words")
            print("private words", file=sys.stderr)
            logging.getLogger("store").critical("private words")
            return super().load_evidence_archive_doc(doc_id)

    store, logged = Talks(), []
    handler = logging.Handler()
    handler.emit = logged.append
    logging.getLogger().addHandler(handler)
    try:
        _night(store, "2026-12-01", (2, 0, 0, 0, 0))
        capsys.readouterr()
        logged.clear()
        monkeypatch.setattr(rl, "_store", lambda: store)
        assert rl.main(["--nights", "14"]) == 0
    finally:
        logging.getLogger().removeHandler(handler)
    said = capsys.readouterr()
    assert "changed=yes" in said.out and "private" not in said.out + said.err and logged == []


def test_a_failure_prints_no_message_of_its_own(capsys, monkeypatch):
    def broken():
        raise RuntimeError("private words")

    monkeypatch.setattr(rl, "_store", broken)
    assert rl.main(["--nights", "14"]) == 3
    said = capsys.readouterr()
    assert said.out == "[replay_lead] failed\n" and "private words" not in said.err


def test_one_odd_night_says_unreadable_and_does_not_end_the_replay(capsys, monkeypatch):
    store = InMemoryStateStore()
    _night(store, "2026-12-01", (2, 0, 0, 0, 0))
    _night(store, "2026-12-02", (2, 0, 0, 0, 0))
    whole = rl.load

    def load(store, day, meta_id):
        if day == "2026-12-02":
            raise KeyError("private words")
        return whole(store, day, meta_id)

    monkeypatch.setattr(rl, "load", load)
    _, lines = _lines(capsys, store, monkeypatch)
    assert lines[0] == "[replay_lead] 2026-12-02 unreadable" and "changed=yes" in lines[1]
    assert lines[-1] == "[replay_lead] nights=2 replayed=1 changed=1"
