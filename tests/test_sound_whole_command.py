"""The whole replay command, run as it would be, with fakes only at the outermost edge: the model, Jamendo, the embedding
model, the catalogue store and the state store. Everything between them is the real code, on the real spend guard."""
from __future__ import annotations

import datetime
import json
import re
from decimal import Decimal

import pytest

from scripts import choose_music as cm
from scripts import replay_music_choice as rp
from src.state_store import FirestoreStateStore
from tests.test_choose_music import Bytes, embed, live, seed
from tests.test_firestore_store import _RecordingFirestoreClient
from tests.test_sound_night_guard import Raw as GuardRaw
from tests.test_sound_night_guard import answer, real_guard

D = Decimal
TRACKS = 80


def title_of(number):
    return f"Quiet Harbour {chr(65 + number // 26)}{chr(65 + number % 26)}"


class ReadingRaw(GuardRaw):
    """Answers each of the three calls from its own prompt, so that every day's reply fits that day's posts."""

    def __init__(self):
        super().__init__([])

    def generate_content(self, **kwargs):
        self.sent.append(kwargs)
        text = kwargs["contents"]
        if "numbered list of music titles" in text:
            return answer({"titles": list(range(1, 9))}, 4500)
        if "candidates" in text:
            return answer({"pick": 1, "why": "ok"})
        posts = json.loads(text.split("The posts, as JSON:\n")[1])
        first = posts[0]["text"]
        word = re.findall(r"[^\W\d_]{5,}", first)[0]
        return answer({"kind": "feeling", "unsaid": f"Left unsaid: {first[:60]}", "posts": [posts[0]["post"], posts[1]["post"]],
                       "quotes": [posts[0]["text"][:12], posts[1]["text"][:12]], "confidence": "medium",
                       "living": f"They are living with {word} on their minds."})


class FakeJamendo:
    def live_track(self, track_id):
        number = int(track_id)
        return live(track_id, title=title_of(number - 1), maker_id=str(100 + number), maker=f"Maker {title_of(number)}")

    def stream_ok(self, track_id):
        return True


class October(datetime.datetime):
    """The clock of the fake ledger, which stands in October 2026."""

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 10, 19, 12, 0, tzinfo=tz)


def test_the_whole_command_runs_14_dates_and_the_invented_days_in_60_calls_and_exits_0(monkeypatch, capsys):
    from google import genai

    from scripts import build_music_catalogue
    from src.sound import catalogue
    from src.zeitgeist import spend_guard

    today = datetime.datetime.now(cm.NEW_YORK).date()
    store = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    days = [f"2026-11-{n:02d}" for n in range(10, 24)]
    for day in days:
        seed(store, day, posts=[f"The kiln stayed lit all night on {day}. Nobody went to bed.",
                                f"Rain again on {day}. The roof will not hold.", "Sale on lamps this week."])
    tracks = [{"id": str(i), "title": title_of(i - 1), "maker_id": str(100 + i), "seconds": 200,
               "licence_url": "https://creativecommons.org/licenses/by/4.0/"} for i in range(1, TRACKS + 1)]
    blobs = Bytes()
    catalogue.save(blobs, catalogue.build(tracks, embed, model=build_music_catalogue.MODEL, revision="r"), today)
    raw, guard = ReadingRaw(), real_guard()
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
    monkeypatch.setattr(genai, "Client", lambda api_key: raw)
    monkeypatch.setattr(build_music_catalogue, "FirestoreStore", lambda state, collection: blobs)
    monkeypatch.setattr(build_music_catalogue, "fastembed_function", lambda: (embed, "r"))
    monkeypatch.setattr(spend_guard, "get_spend_guard", lambda credential_keys=None: guard)
    monkeypatch.setattr(cm.jamendo_api, "client_from_environment", lambda: FakeJamendo())
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp, "datetime", October)
    # month_ceiling allows nothing in October; it has tests of its own in test_replay_music_choice.py.
    monkeypatch.setattr(rp, "month_ceiling", lambda now, cap: D("22.00"))
    code = rp.main(["run", "--max-usd", "2.95", "--invented", *days])
    lines = capsys.readouterr().out.splitlines()
    held = sum((D(hold) for record in store.load_run_records(kind=rp.KIND, limit=99) for hold in record["held_usd"]), D(0))
    print("HOLDS_SUM", held)
    assert lines[0] == "[replay_music_choice] nights=20 calls=60 stopped=0 invented=6", lines
    assert code == 0 and len(raw.sent) == 60 and held <= D("2.95")
