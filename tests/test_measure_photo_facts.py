"""scripts/measure_photo_facts.py: the paid trial of the model's facts, one store record per night. Fakes only; no paid call, no network."""

import io
import json
import re
from decimal import Decimal
from pathlib import Path

from PIL import Image
import pytest

from scripts import measure_photo_facts as measure
from src.sound import see
from src.state_store import InMemoryStateStore
from src.zeitgeist.spend_guard import SpendBlocked

DATES = ("2030-02-03", "2030-02-04")
GOOD = {"subject": "a stage", "boxes": [[0.30, 0.20, 0.50, 0.60]], "confidence": 0.9}


class Fake:
    def __init__(self, replies=None, error=None):
        self.calls = 0
        self._replies, self._error = list(replies or []), error
        self.models = type("Models", (), {"generate_content": self._generate})()

    def _generate(self, **kwargs):
        self.calls += 1
        if self._error is not None:
            raise self._error
        reply = self._replies.pop(0) if self._replies else GOOD
        return type("Reply", (), {"text": reply if isinstance(reply, str) else json.dumps(reply)})()


@pytest.fixture
def checkout(tmp_path):
    folder = tmp_path / "assets" / "pulse"
    folder.mkdir(parents=True)
    for date in DATES:
        buffer = io.BytesIO()
        Image.new("RGB", (600, 400), (30, 50, 80)).save(buffer, "WEBP")
        (folder / f"{date}.webp").write_bytes(buffer.getvalue())
    return tmp_path


def run(checkout, client, dates=DATES, store=None, cap=Decimal("0.50")):
    store = InMemoryStateStore() if store is None else store
    counts = measure.run(store, checkout, client, dates, measure.Budget(cap))
    return store, counts


def test_one_record_per_night_with_the_facts_the_prompt_hash_and_the_model(checkout):
    store, counts = run(checkout, Fake())
    assert counts["stored"] == 2 and counts["calls"] == 2
    for date in DATES:
        record = store.load_run_record(f"photo_facts_trial:{date}")
        assert record["kind"] == "photo_facts_trial" and record["date"] == date and record["run_id"] == f"photo_facts_trial:{date}"
        assert record["prompt_sha256"] == see.FACTS_PROMPT_SHA256 and record["model"] == see.MODEL
        assert set(record["facts"]) == {"focus", "keep", "tones"}
        (box,) = record["facts"]["keep"]
        assert box[0] < 0.30 and box[2] > 0.50 and len(record["facts"]["tones"]) == 3 and len(record["facts"]["focus"]) == 2


def test_a_night_the_model_is_not_sure_of_stores_facts_none(checkout):
    store, counts = run(checkout, Fake([{**GOOD, "confidence": 0.1}, "garbage"]))
    assert counts["stored"] == 2 and counts["none"] == 2
    assert all(store.load_run_record(f"photo_facts_trial:{date}")["facts"] is None for date in DATES)


def test_a_night_already_stored_is_not_asked_again(checkout):
    store, _ = run(checkout, Fake())
    client = Fake()
    _, counts = run(checkout, client, store=store)
    assert client.calls == 0 and counts["kept"] == 2 and counts["stored"] == 0


def test_a_missing_photograph_is_counted_and_costs_nothing(checkout):
    (checkout / "assets" / "pulse" / f"{DATES[0]}.webp").unlink()
    client = Fake()
    store, counts = run(checkout, client)
    assert counts["missing"] == 1 and counts["stored"] == 1 and client.calls == 1
    assert store.load_run_record(f"photo_facts_trial:{DATES[0]}") is None


def test_a_refused_spend_stops_the_run_and_stores_nothing(checkout):
    store, counts = run(checkout, Fake(error=SpendBlocked("no room")))
    assert counts["stopped"] == measure.STOP_BLOCKED and counts["stored"] == 0
    assert store.load_run_records(kind="photo_facts_trial") == []


def test_a_failed_call_stops_the_run_with_its_own_code(checkout):
    _, counts = run(checkout, Fake(error=RuntimeError("down")))
    assert counts["stopped"] == measure.STOP_FAILED and counts["stored"] == 0


def test_the_cap_stops_the_run_before_the_next_call(checkout):
    class Capped(Fake):
        def _generate(self, **kwargs):
            if self.calls:
                raise measure.CapReached("the next call could pass the cap")
            return super()._generate(**kwargs)

    _, counts = run(checkout, Capped())
    assert counts["stored"] == 1 and counts["stopped"] == measure.STOP_CAP


# The command


@pytest.mark.parametrize("cap", ["0.51", "1", "0", "-1", "nan", "inf", "x", ""])
def test_a_cap_above_fifty_cents_or_unreadable_is_refused(cap, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert measure.main(["--max-usd", cap, *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_CAP


def test_outside_actions_it_refuses_without_local_fake(capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert measure.main(["--max-usd", "0.50", *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_OUTSIDE


def test_local_fake_is_refused_in_actions(capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert measure.main(["--max-usd", "0.50", "--local-fake", *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_FAKE_IN_ACTIONS


def test_dates_must_be_dates_and_at_most_fourteen(capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert measure.main(["--max-usd", "0.50", "--local-fake", "../x"]) == 2
    assert measure.main(["--max-usd", "0.50", "--local-fake", *[f"2030-01-{day:02d}" for day in range(1, 16)]]) == 2
    assert capsys.readouterr().out.count("refused=%d" % measure.REFUSE_DATES) == 2


def test_local_fake_runs_on_a_fake_client_and_prints_numbers_only(checkout, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(measure, "ROOT", checkout)
    assert measure.main(["--max-usd", "0.50", "--local-fake", *DATES]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out == ["[measure_photo_facts] nights=2 calls=2 stored=2 kept=0 none=0 missing=0 stopped=0 spent_usd=0.0000"]
    assert str(checkout) not in "".join(out)


def test_dates_come_from_the_environment_when_none_are_given(checkout, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(measure, "ROOT", checkout)
    monkeypatch.setenv("PHOTO_FACTS_DATES", " 2030-02-03, 2030-02-04 ")
    assert measure.main(["--max-usd", "0.50", "--local-fake"]) == 0
    assert "nights=2" in capsys.readouterr().out


# The workflow

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/photo_facts_trial.yml"
MUSIC = ROOT / ".github/workflows/music_run.yml"


def test_only_the_owner_starts_it_by_hand_and_it_can_write_nothing_in_the_repository():
    text = WORKFLOW.read_text(encoding="utf-8")
    on = text[text.index("\non:\n"):text.index("\nconcurrency:\n")]
    assert "workflow_dispatch:" in on and "dates:" in on and "max_usd:" in on
    for trigger in ("schedule", "push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu' &&" in text
    assert "contents: read" in text and "contents: write" not in text
    for banned in ("upload-artifact", "git push", "git commit", "hostinger"):
        assert banned not in text, banned


def test_it_has_the_environment_and_the_queue_of_the_music_run():
    text, music = (path.read_text(encoding="utf-8") for path in (WORKFLOW, MUSIC))
    for pattern in (r"(?s)\nconcurrency:\n.*?\npermissions:\n", r"SPEND_POLICY_SHA256: \"[a-f0-9]{64}\"", r"STATE_STORE_BACKEND: .*", r"GCP_PROJECT_ID: .*",
                    r"FIRESTORE_DATABASE_ID: .*", r"GCP_WIF_PROVIDER: .*"):
        assert re.search(pattern, text).group(0) == re.search(pattern, music).group(0), pattern


def test_the_inputs_reach_the_script_by_the_environment_and_the_cap_is_its_own():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "${{ inputs" not in text.split("      - name: Ask the model", 1)[1].split("run:")[-1]
    assert 'PHOTO_FACTS_DATES: ${{ inputs.dates }}' in text and 'scripts/measure_photo_facts.py --max-usd "$PHOTO_FACTS_MAX_USD"' in text
    assert text.count("GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}") == 2
