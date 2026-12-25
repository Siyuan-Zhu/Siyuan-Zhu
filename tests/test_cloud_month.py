"""The first night of a month in Google Cloud: the edition's job closes the old month of the spending record and opens the new one, and a few minutes later the
music's job, another program on another machine, brings the new one up to date. Both run as their workflow files say, up to the maintenance of the record, which
is the real one in front of a pretended store. No provider, no cloud."""
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re

import pytest

from scripts import cloud_night, cloud_parts, maintain_spend_control as maintenance
from src.zeitgeist import owner_alert
from tests import test_automatic_spend_runtime as months, test_cloud_night as edition, test_cloud_parts as parts

NIGHT = datetime(2026, 11, 1, 8, 47, 1, tzinfo=timezone.utc)
OLD, NEW, NOTE = "2026-10", "2026-11", "handoff_2026-11"
PIN = re.compile(r'SPEND_POLICY_SHA256: "([a-f0-9]{64})"').findall((cloud_night.ROOT / ".github/workflows/daily_zeitgeist.yml").read_text("utf-8"))[0]

SETTLED = {"provider": "gemini", "operation": "generate_content:gemini-3.8-flash", "max_gross_usd": "0.05", "actual_gross_usd": "0.0125", "status": "settled",
           "created_at": "2026-11-01T08:50:00+00:00", "request_sha256": "d" * 64, "provider_request_id": "answer-1", "billing_reference": "provider_usage_v1:" + "b" * 64,
           "request_context": {"max_output_tokens": 4000}}


class Month:
    """The store of both jobs, and what each step that touches it said."""

    def __init__(self, monkeypatch):
        self.patch, self.said, self.paid, self.handed = monkeypatch, [], 0, []
        self.wire, self.sha, _, self.seen = months.setup(monkeypatch, NIGHT)
        monkeypatch.setattr(maintenance, "PrivateFirestoreStore", lambda: self.wire.store)
        monkeypatch.setattr(owner_alert, "notify", lambda **told: None)

    def maintain(self, env, now, capsys):
        def observe(policy, _environ, at, **spare):
            self.wire.observations += 1
            fresh = copy.deepcopy(self.seen)
            for one in (fresh, *fresh["price_snapshots"].values()):
                one["observed_at"] = at.isoformat()
            return fresh

        def real(store, *, expected_policy_sha, **how):
            assert expected_policy_sha == PIN   # both programs go by the same policy
            return months.runtime.maintain_spend_control(store, expected_policy_sha=self.sha, now=now, **how)
        with self.patch.context() as here:
            for name in list(os.environ):
                here.delenv(name)
            for name, value in env.items():
                here.setenv(name, value)
            here.setattr(maintenance, "maintain_spend_control", real)
            here.setattr(maintenance, "observe_provider_metadata", observe)
            code = maintenance.main(["--apply"])
        self.said.append(json.loads(capsys.readouterr().out.splitlines()[-1])["status"])
        return "success" if code == 0 else "failure"

    def edition(self, capsys, now=NIGHT):
        def run(script, given, seconds):
            if "refresh_daily_digest" not in script:
                return "success"
            ended = self.maintain(given, now, capsys)
            if ended == "success":   # what the night spends stands in the new month
                self.wire.docs[NEW]["reservations"]["spent-by-the-edition"] = dict(SETTLED)
                self.wire.versions[NEW] += 1
                Path(given["GITHUB_OUTPUT"]).write_text("publish_required=true\n")
            return ended
        self.patch.setattr(cloud_night, "START_PARTS", True)
        return cloud_night.main(["night"], edition.START, run=run, now=now, keep=lambda *given: 1, keys=lambda: edition.KEYS,
                                hand_over=lambda switches, at, start, sign: self.handed.append(start) or "")

    def music(self, capsys, now=NIGHT + timedelta(minutes=14)):
        def run(script, given, seconds):
            if "night_music.py due" in script:
                Path(given["GITHUB_OUTPUT"]).write_text("due=true\ndate=2026-11-01\n")
            if "night_music.py choose" in script:
                self.paid += 1
            return self.maintain(given, now, capsys) if "maintain_spend_control.py --apply" in script else "success"
        return cloud_parts.main(["music"], parts.START, run=run, now=now, switches=lambda bucket, at: parts.SWITCHES, keys=lambda wanted: dict.fromkeys(wanted, "k"),
                                turn_of=lambda *given: None, starts=lambda root: True)


@pytest.fixture
def month(monkeypatch):
    return Month(monkeypatch)


@pytest.mark.parametrize("answer", ["arrives", "gets lost"])
def test_the_edition_opens_the_month_once_and_the_music_finds_it_open(month, answer, capsys):
    if answer == "gets lost":
        month.wire.unknown_post = 2   # the change is in the store, the answer isn't back
    assert month.edition(capsys) == 0 and month.handed == [True]
    assert month.wire.docs[OLD]["closed_for_rollover"] is True and month.wire.docs[NOTE]["status"] == "complete"
    opened = copy.deepcopy(month.wire.docs[NEW])
    old = copy.deepcopy(month.wire.docs[OLD])
    assert month.music(capsys) == 0 and month.paid == 1
    assert month.said == ["handed_off", "refreshed"]
    now = month.wire.docs[NEW]
    assert now["reservations"] == opened["reservations"] and "spent-by-the-edition" in now["reservations"]
    assert now["providers"]["apify"]["credit_baseline_usd"] == opened["providers"]["apify"]["credit_baseline_usd"]   # no credit is counted twice
    assert month.wire.docs[OLD] == old and month.wire.docs[NOTE]["status"] == "complete"


def test_a_change_of_month_that_never_arrived_stops_the_night_before_any_paid_step_of_either_program(month, capsys):
    month.wire.unknown_before_post = 2
    assert month.edition(capsys) == 1 and month.handed == [False]   # so the music isn't started
    sent = len(month.wire.posts)
    assert month.music(capsys) == 1 and month.paid == 0   # not even when somebody starts it by hand
    assert month.said == ["blocked", "blocked"] and len(month.wire.posts) == sent and NEW not in month.wire.docs


def test_after_the_owners_repair_the_next_start_opens_the_month_and_the_music_follows(month, capsys):
    month.wire.unknown_before_post = 2
    month.edition(capsys)
    later = NIGHT + timedelta(minutes=30)
    months.free(month.wire, month.sha, now=later)
    assert month.edition(capsys, later) == 0 and month.music(capsys, later + timedelta(minutes=14)) == 0
    assert month.said == ["blocked", "handed_off", "refreshed"] and month.paid == 1
