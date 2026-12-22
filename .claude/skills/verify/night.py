"""night.py right|alone|down: a whole music night with scripted model answers.

alone: no earlier night is stored, so no reader can compare. down: the first model call breaks.
"""

import dataclasses
import json
import os
from pathlib import Path
import sys
import tempfile

os.environ["ZEITGEIST_MUSIC_CHOOSER"] = "measured"

from scripts import choose_music  # noqa: E402
from src.sound import roles  # noqa: E402
from src.state_store import InMemoryStateStore  # noqa: E402
from tests import test_sound_measured_run as made  # noqa: E402
from tests.test_sound_roles import Model  # noqa: E402


def main(how: str) -> int:
    choose_music.FEED = Path(tempfile.mkdtemp()) / "feed.json"
    made.write_feed(choose_music.FEED, *([] if how == "alone" else [(made.YESTERDAY, "Ember", "Warmth")]))
    store = InMemoryStateStore()
    made.seed(store, made.YESTERDAY, posts=["They counted the last coins at noon."], word="Ember")
    read = choose_music.read_edition
    choose_music.read_edition = lambda kept, day: dataclasses.replace(read(kept, day), post_ids=(day,))
    model = Model(*([RuntimeError("down")] if how == "down" else []))
    model.count_tokens = None
    line, store, _ = made.run(store, raw=model, guard=made.Receipts(*["0.02"] * 10))
    night = made.record(store)
    print(json.dumps({name: night.get(name) for name in ("roles", "looks", "chosen_by", "held_usd", "cost_usd")}, indent=1))
    said = [night["roles"][reader] for reader in roles.READERS]
    expected = {
        "right": set(said) == {"answered"} and len(night["held_usd"]) == len(night["cost_usd"]) == 7,
        "alone": set(said) == {"no_other_nights"} and night["chosen_by"] == "arithmetic",
        "down": "call_failed" in night["roles"].values() and night["cost_usd"][0] == night["held_usd"][0],
    }[how]
    print(line.strip())
    return 0 if expected and night["reason"] == "chosen" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
