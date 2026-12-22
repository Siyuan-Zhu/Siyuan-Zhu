"""One edition a night, whoever starts it: the job in Google Cloud and GitHub's own run half an hour behind it, on one store and one claim.
The nights are those of tests/test_failed_night_retry.py; the names of the cloud's run are the ones scripts/cloud_night.py gives."""
from datetime import timedelta
import io
import subprocess
import threading
import urllib.error

import pytest

from scripts import cloud_night
from src import cloud_identity
from src.zeitgeist.edition_execution import EditionExecution
from tests.test_edition_execution import NOW
from tests.test_failed_night_retry import CLAIMS, GENERATION, MAINTENANCE, Night, never, unanswered_paid_call
from tests.test_owner_repair import FakeClient

SAME = "a" * 40
ORDERS = [("cloud", "cloud"), ("cloud", "github"), ("github", "cloud")]


class CloudNight(Night):
    """The simulated night, with starts from Google Cloud as well as from GitHub."""

    cloud = None

    def place(self, trigger):
        if self.cloud is None:
            return super().place(trigger)
        for name, value in self.cloud.items():
            self.patch.setenv(name, value)
        return dict(self.cloud)

    def start_from(self, place, generation, *, execution="aaaaa", minutes=0, **kwargs):
        outer = self.patch
        self.cloud = cloud_night.machine({"CLOUD_RUN_JOB": "zeitgeist-engine", "CLOUD_RUN_EXECUTION": f"zeitgeist-engine-{execution}",
                                          "TARGET_REPOSITORY": "Siyuan-Zhu/Siyuan-Zhu"}, self.start + timedelta(minutes=minutes), SAME) if place == "cloud" else None
        try:
            with outer.context() as self.patch:
                return self.run(generation, minutes=minutes, **kwargs)
        finally:
            self.cloud, self.patch = None, outer


@pytest.fixture
def night(tmp_path, monkeypatch):
    return CloudNight(tmp_path, monkeypatch)


@pytest.mark.parametrize("first, second", ORDERS)
def test_a_start_after_a_failed_night_pays_nothing(night, tmp_path, monkeypatch, first, second):
    _, work = unanswered_paid_call(tmp_path, monkeypatch)
    error, commands, _ = night.start_from(first, work)
    assert error is not None and commands == [MAINTENANCE, GENERATION]
    before = night.claim
    assert before["owner"].startswith("zeitgeist-engine-" if first == "cloud" else "github-")
    error, commands, _ = night.start_from(second, never, execution="bbbbb", minutes=33)
    assert str(error) == "Edition requires existing-work reconciliation, not new inference" and commands == []
    assert night.claim == before


@pytest.mark.parametrize("first, second", ORDERS)
def test_a_start_during_the_night_pays_nothing_and_leaves_the_first_one_alone(night, first, second):
    seen = {}

    def busy():
        seen["claim"], now = night.claim, night.now
        seen["second"] = night.start_from(second, never, execution="bbbbb", minutes=3)
        night.now = now
        assert night.claim == seen["claim"]
        raise RuntimeError("the end of the test")

    night.start_from(first, busy)
    error, commands, _ = seen["second"]
    assert "Edition requires existing-work reconciliation" in str(error) and commands == []


def test_two_starts_in_the_same_moment_give_one_claim():
    for _ in range(50):
        shared, gate, won, lost = FakeClient(), threading.Barrier(2), [], []
        real, lock = shared.commit_documents, threading.Lock()

        def together(writes, real=real, gate=gate, lock=lock):
            gate.wait(5)   # both have read that no claim is there
            with lock:
                real(writes)

        shared.commit_documents = together

        def begin(owner, shared=shared, won=won, lost=lost):
            execution = EditionExecution(shared, edition="2026-12-24", owner=owner)
            try:
                won.append(execution.claim(now=NOW, source_revision=SAME, trigger="schedule")["owner"])
            except Exception as error:
                lost.append(type(error).__name__)

        both = [threading.Thread(target=begin, args=(owner,)) for owner in ("zeitgeist-engine-aaaaa", "github-1001-1")]
        [thread.start() for thread in both]
        [thread.join(10) for thread in both]
        assert len(won) == 1 and lost == ["PublicationConflict"]
        assert shared.docs[(CLAIMS, "2026-12-24")][0]["owner"] == won[0]


# The backup: the cloud's run stops before anything is paid, and GitHub's run makes the edition


def _maintenance_fails(night, monkeypatch, *, killed=False):
    """The cloud's run ends in the check of the budget, by a refusal or because its machine is gone."""
    def refused(command, **kwargs):
        assert command[1] == MAINTENANCE
        raise subprocess.CalledProcessError(2, command, output="")
    with monkeypatch.context() as patch:
        if killed:
            patch.setattr(EditionExecution, "transition", lambda *a, **k: None)   # nothing is written after the claim
        night.runner = refused
        try:
            return night.start_from("cloud", never)
        finally:
            night.runner = None


@pytest.mark.parametrize("killed, stage", [(False, "blocked"), (True, "preflight")])
def test_githubs_run_makes_the_edition_when_the_clouds_run_stopped_before_paid_work(night, monkeypatch, killed, stage):
    error, _, _ = _maintenance_fails(night, monkeypatch, killed=killed)
    assert error is not None and night.claim["stage"] == stage
    made = []
    night.start_from("github", lambda: made.append(1), minutes=33)
    assert made == [1] and night.claim["owner"].startswith("github-") and night.claim["attempt"] == 2


@pytest.mark.parametrize("owner, again", [("github-1001-1", "github-1002-1"), ("zeitgeist-engine-aaaaa", "zeitgeist-engine-bbbbb")])
def test_the_same_place_still_needs_a_new_commit_after_a_refusal(owner, again):
    shared = FakeClient()
    first = EditionExecution(shared, edition="2026-12-24", owner=owner)
    first.claim(now=NOW, source_revision=SAME, trigger="schedule")
    first.transition("blocked", failure_category="spend_maintenance", now=NOW)
    with pytest.raises(RuntimeError, match="Deterministic failure"):
        EditionExecution(shared, edition="2026-12-24", owner=again).claim(now=NOW + timedelta(minutes=33), source_revision=SAME, trigger="schedule")


@pytest.mark.parametrize("silent, answered", [(0, True), (2, True), (3, False)])
def test_a_silent_machine_is_asked_for_the_token_three_times(silent, answered):
    asked, slept = [], []

    def opener(request, timeout):
        asked.append(request.full_url)
        if len(asked) <= silent:
            raise urllib.error.URLError("no answer")
        return io.BytesIO(b'{"access_token": "short-lived", "expires_in": 3599}')
    if answered:
        assert cloud_identity.job_token(opener, slept.append) == ("short-lived", 3599.0)
    else:
        with pytest.raises(urllib.error.URLError):
            cloud_identity.job_token(opener, slept.append)
    assert len(asked) == min(silent + 1, 3) and slept == [1, 3][:silent]
