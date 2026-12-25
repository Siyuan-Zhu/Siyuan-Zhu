"""An edition that is stored and not pushed: the next start pushes it, pays nothing for it, and the nights after it come out.

The refresh, the pipeline, the publisher and git are the real ones, on the made-up store and clock of tests/test_cloud_clashes.py. A run
that dies stops at one of its writes, before or after it, and from there on it reaches neither the store nor GitHub nor the owner. A
later start is a new checkout.
"""
import json
import threading
from types import SimpleNamespace

import pytest

from scripts import publish_readme
from src import state_store
from src.zeitgeist import edition_approval, edition_pictures, owner_alert, visual_router
from src.zeitgeist.adk_pipeline import ZeitgeistADKOrchestrator
from src.zeitgeist.publication import MANIFEST_PATH, write_publication_manifest
from tests import test_cloud_clashes as clashes
from tests.test_cloud_clashes import CLOUD, GITHUB, NEW, OLD, PREFIX, Clash, git, yesterday  # noqa: F401  (yesterday is a fixture)

KEPT, CLAIMS = PREFIX + "evidence_archive", PREFIX + "editorial_executions"
NIGHTS = (NEW, "2026-10-31", "2026-11-01")
COMMIT = "profile_state+pulse_history+pulse_feed+pulse_votes"
NOT_PUBLIC = "Current pulse date does not match publication manifest"
RECONCILE = "Edition requires existing-work reconciliation, not new inference"
PHOTOGRAPH = "https://api.unsplash.com/photos/made-up/download"


class Dies(BaseException):
    """The machine is gone. Nobody catches this one as an error."""


class Nights(Clash):
    def __init__(self, folder, yesterday, patch):  # noqa: F811
        super().__init__(3, folder, yesterday, patch)
        self.patch, self.steps, self.dies_at, self.dead, self.told, self.alerts = patch, [], None, False, [], []
        patch.setattr(state_store, "git_commit_and_push_with_retry", publish_readme.git_commit_and_push_with_retry)
        documents, commit, collection, inner = self.documents, self.documents.commit_documents, self.documents.collection, state_store.subprocess.run

        def writes(name):
            held = collection(name).document

            def document(doc_id):
                one = held(doc_id)
                return SimpleNamespace(get=self.alive(one.get), set=lambda value: self.step(f"{name.removeprefix(PREFIX)}/{doc_id}", lambda: one.set(value)))
            return SimpleNamespace(document=document, stream=lambda: [])
        documents.collection = writes
        documents.commit_documents = lambda changes: self.step("+".join(name.removeprefix(PREFIX) for name, *_ in changes), lambda: commit(changes))

        def run(command, **kwargs):
            return self.step("push", lambda: inner(command, **kwargs)) if command[1] == "push" else self.alive(inner)(command, **kwargs)
        patch.setattr(state_store.subprocess, "run", run)
        patch.setattr(edition_pictures, "subprocess", state_store.subprocess)
        patch.setattr(owner_alert, "emit", lambda entry, **_: self.dead or self.alerts.append(entry["jsonPayload"]) or True)
        patch.setattr(visual_router, "_ping_unsplash_download_location", lambda url: self.step("photographer", lambda: self.told.append(url) or True))
        patch.setattr(edition_pictures, "PIECE_CHARS", 40_000)   # so that there are several

    def checkout(self):
        """As GitHub's job has it: the newest commit alone, without the ones before."""
        root = self.folder / f"checkout{len(list(self.folder.iterdir()))}"
        git(self.folder, "clone", "-q", "--depth", "1", f"file://{self.origin}", str(root))
        return root

    def alive(self, work):
        def only(*args, **kwargs):
            if self.dead:
                raise Dies
            return work(*args, **kwargs)
        return only

    def step(self, name, work):
        """One write to the outside. The run dies before or after the one that dies_at names, and stays dead."""
        self.alive(lambda: None)()
        for when in ("before", "after"):
            self.steps.append((when, name))
            if self.dies_at and self.dies_at(when, name):
                self.dead = True
                raise Dies
            if when == "before":
                result = work()
        return result

    def start(self, env, day=NEW, hours=0.0):
        """One start of the night of that day, in a new checkout. Returns how it ended."""
        self.dead = False
        self.turns.now, self.steps = (NIGHTS.index(day) * 24 + hours) * 3600, []
        self.patch.setattr(clashes, "NEW", day)
        try:
            return "made" if self.edition(env, day) else "nothing to make"
        except Dies:
            return "died"
        except (RuntimeError, ValueError, AssertionError) as error:
            return str(error).splitlines()[0]
        finally:
            self.dead, self.dies_at = False, None

    def later(self):
        """GitHub's start 33 minutes later, then the two nights after."""
        return [self.start(GITHUB, hours=0.55), self.start({**CLOUD, "CLOUD_RUN_EXECUTION": "engine-2"}, NIGHTS[1]),
                self.start({**CLOUD, "CLOUD_RUN_EXECUTION": "engine-3"}, NIGHTS[2])]

    def commits(self):
        return git(self.origin, "log", "--reverse", "--format=%H", "main").split()

    def shown(self):
        """The date that main shows after each commit, oldest first."""
        return [json.loads(git(self.origin, "show", f"{commit}:assets/pulse_manifest.json"))["date"] for commit in self.commits()]

    def pictures(self, commit="main"):
        return git(self.origin, "ls-tree", "-r", commit, "assets/daily_pulse.svg", "assets/daily_pulse_light.webp", "assets/daily_pulse_dark.webp",
                   "assets/pulse_manifest.json", "assets/pulse/")

    def dies(self, name, when="after", env=CLOUD, **at):
        """A start that dies at its first write of that name."""
        self.dies_at = lambda moment, step: (moment, step) == (when, name)
        assert self.start(env, **at) == "died"

    def held(self, name=edition_pictures.NAME):
        return self.documents.docs[KEPT, name][0]

    def refuses_as_before(self):
        """Nothing goes out, nothing more is paid, and the owner hears each time that a saved edition isn't public."""
        assert self.later() == [NOT_PUBLIC] * 3
        assert self.shown() == [OLD] and self.paid == [NEW]
        assert [alert["code"] for alert in self.alerts if alert["class"] != "heartbeat"][-3:] == ["saved-edition-not-public"] * 3

    def comes_out(self, good, later=("nothing to make", "made", "made")):
        """Main shows each night once, the first with the pictures of a night without a fault, and each was paid once."""
        assert self.later() == list(later)
        assert self.shown() == [OLD, *NIGHTS] and self.paid == list(NIGHTS)
        assert self.pictures(self.commits()[1]) == good.pictures


@pytest.fixture
def nights(tmp_path, yesterday, monkeypatch):  # noqa: F811
    return Nights(tmp_path, yesterday, monkeypatch)


@pytest.fixture(scope="module")
def good(tmp_path_factory, yesterday):  # noqa: F811
    """The same night without a fault: the pictures on main, and each write that it makes."""
    with pytest.MonkeyPatch.context() as patch:
        night = Nights(tmp_path_factory.mktemp("good"), yesterday, patch)
        assert night.start(CLOUD) == "made" and night.shown() == [OLD, NEW]
        return SimpleNamespace(pictures=night.pictures(), writes=[name for when, name in night.steps if when == "after"])


# A night's writes, in their order: two of the claim, the pieces and their head, the edition, two of the claim, the push, the claim.
PIECES = 4
BEFORE, STORED = range(2, 2 + PIECES + 1), range(2 + PIECES + 1, 2 + PIECES + 6)


def test_the_pictures_are_kept_before_the_edition_is_stored(good):
    pieces = [f"evidence_archive/{edition_pictures.NAME}:{number}" for number in range(PIECES)]
    assert good.writes == ["editorial_executions"] * 2 + pieces + [f"evidence_archive/{edition_pictures.NAME}", COMMIT] + [
        "editorial_executions"] * 2 + ["push", "editorial_executions"]


@pytest.mark.parametrize("write", STORED)
def test_a_run_that_dies_after_it_stored_the_edition_costs_no_night(nights, good, write):
    count = iter(range(100))
    nights.dies_at = lambda when, name: when == "after" and next(count) == write
    assert nights.start(CLOUD) == "died"
    nights.comes_out(good)


@pytest.mark.parametrize("write", BEFORE)
def test_nothing_of_an_edition_that_was_never_stored_goes_out(nights, write):
    count = iter(range(100))
    nights.dies_at = lambda when, name: when == "after" and next(count) == write
    assert nights.start(CLOUD) == "died"
    assert nights.later() == [RECONCILE, "made", "made"]
    assert nights.shown() == [OLD, *NIGHTS[1:]] and nights.paid == list(NIGHTS)


@pytest.mark.parametrize("word", ["fetch", "push"])
def test_a_minute_without_github_costs_no_night(nights, good, monkeypatch, word):
    inner, away = state_store.subprocess.run, [True]
    monkeypatch.setattr(state_store.subprocess, "run", lambda command, **kwargs: SimpleNamespace(returncode=128, stdout="", stderr="")
                        if away and command[1] == word else inner(command, **kwargs))
    assert nights.start(CLOUD) == "the edition was not published"
    # While GitHub is still away, a start ends as it always did.
    assert nights.start(GITHUB, hours=0.55) == NOT_PUBLIC
    away.clear()
    nights.comes_out(good)


def test_a_fetch_that_fails_right_after_the_push_does_not_cost_the_night_that_comes_next(nights, good, monkeypatch):
    nights.dies(COMMIT)
    inner, pushed = state_store.subprocess.run, []

    def run(command, **kwargs):
        if command[1] == "fetch" and pushed and len(nights.paid) == 1:   # until this start has made its own edition
            raise OSError("GitHub is away")
        if command[1] == "push":
            pushed.append(command)
        return inner(command, **kwargs)
    monkeypatch.setattr(state_store.subprocess, "run", run)
    assert nights.start({**CLOUD, "CLOUD_RUN_EXECUTION": "engine-2"}, NIGHTS[1]) == "made"
    assert nights.shown() == [OLD, *NIGHTS[:2]] and nights.paid == list(NIGHTS[:2])


def test_a_start_that_dies_while_it_pushes_leaves_the_rest_to_the_next(nights, good):
    nights.dies(COMMIT)
    nights.dies("push", "before", GITHUB, hours=0.55)
    nights.dies("push", "after", GITHUB, hours=1.55)
    nights.comes_out(good)


@pytest.fixture
def with_a_photograph(monkeypatch):
    """The edition's picture is a photograph whose maker has to be told."""
    real = ZeitgeistADKOrchestrator._run_staged

    def staged(self, *args, **kwargs):
        result = real(self, *args, **kwargs)
        self.last_published_pulse.attribution["download_location"] = PHOTOGRAPH
        return result
    monkeypatch.setattr(ZeitgeistADKOrchestrator, "_run_staged", staged)
    monkeypatch.setenv("ZEITGEIST_LIVE_UNSPLASH", "1")


def _wrong_byte(docs):
    record = docs[KEPT, edition_pictures.NAME + ":1"][0]
    record["piece"] = record["piece"][:500] + ("A" if record["piece"][500] != "A" else "B") + record["piece"][501:]


def _missing_piece(docs):
    del docs[KEPT, edition_pictures.NAME + ":1"]


def _another_edition(docs):
    docs[KEPT, edition_pictures.NAME][0]["publication_id"] = "0" * 20


def _no_head(docs):
    del docs[KEPT, edition_pictures.NAME]


def _of_a_rehearsal(docs):
    """A rehearsal's store is the same database under another prefix."""
    for path in [path for path in docs if path[0] == KEPT]:
        docs["staging_cloud_1_evidence_archive", path[1]] = docs.pop(path)


@pytest.mark.parametrize("fault", [_wrong_byte, _missing_piece, _another_edition, _no_head, _of_a_rehearsal])
def test_pictures_that_are_not_whole_and_its_own_are_never_pushed(nights, with_a_photograph, fault):
    nights.dies(COMMIT)
    fault(nights.documents.docs)
    nights.refuses_as_before()
    assert nights.told == []   # nor does the photographer's side hear of a use that doesn't come


def test_it_only_pushes_forward(nights):
    """A take-down puts the store back to the edition before. When its own push fails, main is ahead of the store. That stops as it always
    did, even with the pictures of the edition in the store at hand: a take-down is finished by its own tool."""
    assert nights.start(CLOUD) == "made"
    held = dict(nights.documents.docs)
    assert nights.start({**CLOUD, "CLOUD_RUN_EXECUTION": "engine-2"}, NIGHTS[1]) == "made"
    for path in held:
        if path[0] == KEPT or path in [(clashes.PROFILE, "daily_pulse"), (PREFIX + "pulse_feed", "v1")]:
            nights.documents.docs[path] = held[path]
    before = nights.commits()
    assert nights.held()["publication_id"] == nights.documents["daily_pulse"]["publication_id"]
    assert nights.start(GITHUB, NIGHTS[1], hours=0.55) == NOT_PUBLIC
    assert nights.commits() == before and nights.paid == list(NIGHTS[:2])


def test_another_edition_of_the_same_day_is_left_to_a_person(nights):
    """Main shows one edition of that day and the store holds another, both whole. Neither is newer, so a start doesn't choose between them."""
    nights.dies(COMMIT)
    assert nights.start(GITHUB, hours=0.55) == "nothing to make" and nights.shown() == [OLD, NEW]
    root = nights.checkout()
    manifest = json.loads((root / MANIFEST_PATH).read_text())
    plate = root / "assets/daily_pulse_dark.webp"
    plate.write_bytes(plate.read_bytes() + b" ")
    write_publication_manifest(root, archive_path=f"assets/pulse/{NEW}.webp",
                               **{key: value for key, value in manifest.items() if key not in ("version", "files", "publication_id")})
    git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qam", "another edition of that day")
    git(root, "push", "-q", "origin", "main")
    before = nights.commits()
    assert nights.start(GITHUB, hours=1.0) == nights.start({**CLOUD, "CLOUD_RUN_EXECUTION": "engine-2"}, NIGHTS[1]) == (
        "Canonical/public identity mismatch; recovery required")
    assert nights.commits() == before and nights.paid == [NEW]


def test_a_stored_edition_that_is_held_or_not_approved_is_not_pushed(nights, good, monkeypatch):
    nights.dies(COMMIT)
    assert nights.start({**GITHUB, "ZEITGEIST_REVIEW_HOLD_DATE": NEW}, NIGHTS[1]) == NOT_PUBLIC
    with monkeypatch.context() as patch:
        patch.setitem(edition_approval.HELD_EDITIONS, NEW, frozenset())
        nights.refuses_as_before()
    nights.comes_out(good)


def test_the_photographers_side_is_told_before_the_push(nights, good, with_a_photograph):
    nights.dies(COMMIT)
    assert nights.told == []
    assert nights.start(GITHUB, hours=0.55) == "nothing to make"
    writes = [name for when, name in nights.steps if when == "after"]
    assert nights.told == [PHOTOGRAPH] and writes[:2] == ["photographer", "push"]
    nights.comes_out(good)


def test_an_edition_whose_photographers_side_did_not_answer_goes_out_once_it_does(nights, good, with_a_photograph, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(visual_router, "_ping_unsplash_download_location", lambda url: False)
        assert "reconcile retained bundle" in nights.start(CLOUD)
        assert nights.start(GITHUB, hours=0.55) == NOT_PUBLIC and nights.shown() == [OLD]
    nights.comes_out(good)


def test_an_edition_that_is_taken_down_while_a_start_is_about_to_push_it_stays_down(nights, with_a_photograph, monkeypatch):
    nights.dies(COMMIT)

    def taken_down_meanwhile(url):
        for path in [(clashes.PROFILE, "daily_pulse"), (PREFIX + "pulse_feed", "v1")]:
            nights.documents.docs[path] = (nights.yesterday.docs[path], 9)
        return True
    monkeypatch.setattr(visual_router, "_ping_unsplash_download_location", taken_down_meanwhile)
    assert nights.start(GITHUB, hours=0.55) == NOT_PUBLIC and nights.shown() == [OLD]
    assert (PREFIX + "run_records", edition_pictures.pushed_id(NEW)) not in nights.documents.docs


def test_a_store_that_does_not_take_the_pictures_costs_nothing(nights, good, monkeypatch, capsys):
    save = state_store.FirestoreStateStore.save_evidence_archive_doc

    def refuses(self, name, record):
        raise RuntimeError("no")
    late = threading.Event()

    def slow(self, name, record):
        late.wait(5)
        save(self, name, record)
    monkeypatch.setattr(state_store.FirestoreStateStore, "save_evidence_archive_doc", refuses)
    assert nights.start(CLOUD) == "made"
    monkeypatch.setattr(edition_pictures, "KEEP_SECONDS", 0.05)
    monkeypatch.setattr(state_store.FirestoreStateStore, "save_evidence_archive_doc", slow)
    assert nights.start(CLOUD, NIGHTS[1]) == "made"
    late.set()
    for thread in [thread for thread in threading.enumerate() if thread.name == "edition-pictures"]:
        thread.join(5)
    assert capsys.readouterr().out.count("edition_pictures=not_kept\n") == 2
    assert (KEPT, edition_pictures.NAME) not in nights.documents.docs   # what comes too late has no head
    assert nights.shown() == [OLD, *NIGHTS[:2]] and nights.pictures(nights.commits()[1]) == good.pictures


@pytest.mark.parametrize("at", [100, 150, 200, 250, 300])
def test_a_second_start_while_the_first_still_works_gives_one_commit(nights, good, monkeypatch, at):
    """The first stores its edition after about a minute and works on its private records for three more."""
    monkeypatch.setitem(clashes.__dict__, "RECORDS", (170, 190))
    ends = {}
    nights.turns.lane("first", lambda: ends.update(first=nights.edition(CLOUD, NEW)), 0.0)
    nights.turns.lane("second", lambda: ends.update(second=nights.edition(GITHUB, "second")), float(at))
    nights.turns.run()
    assert ends == {"first": True, "second": False} and nights.paid == [NEW]
    assert nights.shown() == [OLD, NEW] and nights.pictures() == good.pictures
    assert nights.documents.docs[CLAIMS, NEW][0]["stage"] == "published"


@pytest.mark.parametrize("note", ["written", "refused"])
def test_the_claim_stays_with_the_run_that_died_and_the_push_has_a_record_of_its_own(nights, monkeypatch, note):
    nights.dies(COMMIT)
    claim = nights.documents.docs[CLAIMS, NEW]
    if note == "refused":
        monkeypatch.setattr(state_store.FirestoreStateStore, "save_run_record", lambda *_: 1 / 0)
    assert nights.start(GITHUB, hours=0.55) == "nothing to make" and nights.shown() == [OLD, NEW]
    assert nights.documents.docs[CLAIMS, NEW] == claim
    record = nights.documents.docs.get((PREFIX + "run_records", edition_pictures.pushed_id(NEW)))
    assert (record is None) if note == "refused" else (
        record[0]["publication_id"], record[0]["pushed_by"]) == (nights.documents["daily_pulse"]["publication_id"], GITHUB["GITHUB_RUN_ID"])


def test_a_night_without_a_fault_never_looks_for_the_pictures(nights, monkeypatch):
    monkeypatch.setattr(edition_pictures, "_push", lambda *_: pytest.fail("looked"))
    assert [nights.start(CLOUD), nights.start(GITHUB, hours=0.55), nights.start({**CLOUD, "CLOUD_RUN_EXECUTION": "engine-2"}, NIGHTS[1])] == [
        "made", "nothing to make", "made"]
