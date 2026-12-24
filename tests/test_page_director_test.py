"""The art director's own test, with an invented director, invented pages and no money: what it counts, when it stops, and that nothing is paid twice."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import re
from types import SimpleNamespace
from unittest import mock

from PIL import Image
import pytest

from scripts import page_director_test as test
from src.site_publish import director, director_ask, director_pages
from src.site_publish.director import Page
from src.state_store import InMemoryStateStore
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_compare_notice import FakeGuard
from tests.test_page_director import MARKS, look, photograph

NOON = datetime(2030, 1, 5, 17, tzinfo=timezone.utc)
NAMES = {"space: whole": "whole, words under it", "space: edge": "window, words under it", "space: corner": "corner", "drawn: in the sky": "whole, words in it"}


@pytest.fixture
def nights(tmp_path):
    for number in range(24):
        folder = tmp_path / f"2030-01-{number + 1:02}"
        folder.mkdir()
        (folder / "record.json").write_text(json.dumps({"word": f"Lantern{number}", "phrase": "A light is kept.", "piece": {"title": "Slow Snow"}}))
        (folder / "photo.jpg").write_bytes(photograph())
        Image.new("RGB", (40, 30)).save(folder / f"{folder.name}.webp")
    return test.read_nights(tmp_path)


def picture(of: str) -> bytes:
    data = io.BytesIO()
    image = Image.new("RGB", (8, 8))
    image.save(data, "JPEG", comment=of.encode())
    return data.getvalue()


def the_pages(names=NAMES):
    return lambda night, marks: ([Page(name, NAMES[name], picture(f"{name} of {night.day}")) for name in names], Path("work"), {})


def the_spoil(night, page, how, work):
    return Page(page.name, page.composition, picture(f"spoiled {page.name} of {night.day}"))


class Director:
    """Answers by a rule: which(names of the shown pages, times it was asked to look) gives the name of a page, or "none"."""

    def __init__(self, which, usage=(9000, 13000), text=None, blind=False):
        self.which, self.usage, self.text, self.blind, self.asked, self.models = which, usage, text, blind, [], self

    def generate_content(self, model, contents, config):
        *pictures, question = contents
        names = [re.search(rb"(spoiled )?(space|drawn): [a-z ]+(?= of 2)", part.inline_data.data) for part in pictures]
        shown = [name[0].decode() for name in names if name]
        self.asked.append(shown)
        if not shown:
            answer = MARKS
        else:
            letters = "ABCDEF"[:len(shown)]
            named = self.which(shown, sum(map(bool, self.asked)))
            answer = look(letters, "none", fits="x", decides="") if named == "none" else look(
                letters, letters[shown.index(named)], fits=[letter for letter, name in zip(letters, shown) if self.blind or name == named or not name.startswith("spoiled")])
        usage = SimpleNamespace(prompt_token_count=self.usage[0], total_token_count=self.usage[1])
        return SimpleNamespace(text=self.text or json.dumps(answer), usage_metadata=usage)

    def count_tokens(self, **_):
        raise AssertionError("the invented guard never counts")


class Guard(FakeGuard):
    def counted_genai_admission(self, *given, max_input_image_side):
        return super().counted_genai_admission(*given) | {"admitted_input_tokens": 9000, "input_token_usd_per_million": "1.50", "output_token_usd_per_million": "7.50"}


def good(shown, _):
    return min(name for name in shown if not name.startswith("spoiled"))


def run(nights, tmp_path, director, store=None, pages=None, cap="5", guard=None, now=NOON):
    return test.run_test(nights, tmp_path / "work", director, guard or Guard("0.09"), store or InMemoryStateStore(), max_usd=Decimal(cap), now=lambda: now,
                         pages=pages or the_pages(), spoil=the_spoil)


def test_a_director_that_looks_and_varies_passes(nights, tmp_path):
    said = run(nights, tmp_path, Director(good))
    assert said["looks"] == {"nights": 12, "misses": 0, "same": 12, "unseen": 0, "passed": True}
    assert said["varies"] | {"compositions": 0} == {"nights": 24, "repeats": 0, "avoidable": 0, "plain": 6, "last_way_out": 0, "compositions": 0, "passed": True}
    assert said["stopped"] is None


def test_the_first_questions_of_part_1_are_not_paid_again_in_part_3(nights, tmp_path):
    asked = Director(good)
    said = run(nights, tmp_path, asked)
    assert (said["calls"], sum(not shown for shown in asked.asked)) == (24 + 24 + 24, 24)


def test_a_director_that_names_the_spoiled_page_fails_early_and_part_3_is_not_asked(nights, tmp_path):
    said = run(nights, tmp_path, Director(lambda shown, _: next((name for name in shown if name.startswith("spoiled")), "none")))
    assert (said["looks"]["nights"], said["looks"]["misses"], said["looks"]["passed"], said["varies"]) == (1, 2, False, None)


def test_a_director_that_changes_its_mind_with_the_order_fails_early(nights, tmp_path):
    said = run(nights, tmp_path, Director(lambda shown, times: sorted(name for name in shown if not name.startswith("spoiled"))[times % 2]))
    assert said["looks"] == {"nights": 4, "misses": 0, "same": 0, "unseen": 0, "passed": False}


def test_one_page_a_night_is_spoiled_and_both_choices_see_the_same_one(nights, tmp_path):
    asked = Director(good)
    run(nights, tmp_path, asked)
    looks = [shown for shown in asked.asked if shown][:24]
    for one, two in zip(looks[::2], looks[1::2]):
        assert sorted(one) == sorted(two) and one != two and sum(name.startswith("spoiled space: ") for name in one) == 1


def test_a_director_that_mostly_says_none_fails_part_3(nights, tmp_path):
    said = run(nights, tmp_path, Director(lambda shown, _: good(shown, 0) if len(shown) > 3 or any("spoiled" in name for name in shown) else "none"), pages=the_pages())
    assert said["varies"]["last_way_out"] > test.MOST_LAST and said["varies"]["passed"] is False


def test_nights_that_allow_only_the_plain_page_are_counted_against_the_list(nights, tmp_path):
    with mock.patch.object(test, "LEAST_PAGES", 1):
        said = run(nights, tmp_path, Director(lambda shown, _: next((name for name in shown if "spoiled" not in name), "none")), pages=the_pages(["space: whole", "space: edge"]))
    assert (said["varies"]["plain"], said["varies"]["avoidable"], said["varies"]["passed"]) == (12, 0, False)
    assert said["varies"]["repeats"] == 22


def test_a_night_with_too_few_pages_is_left_out_of_part_1(nights, tmp_path):
    few = {night.day for night in nights[:12]}
    pages = lambda night, marks: the_pages(["space: whole"] if night.day in few else NAMES)(night, marks)
    store = InMemoryStateStore()
    assert run(nights, tmp_path, Director(good), store, pages)["looks"]["nights"] == 12
    kept = [record for record in store.load_run_records(kind=f"{test.KIND}_choice", limit=99) if "spoiled" in record]
    assert len(kept) == 24 and not {record["date"] for record in kept} & few


def test_a_director_whose_answers_are_broken_has_not_chosen(nights, tmp_path):
    for silent in (Director(good, text="I like the first one."), Director(lambda *_: "none")):
        said = run(nights, tmp_path, silent)
        assert (said["looks"]["nights"] <= 4, said["looks"]["same"], said["looks"]["passed"], said["varies"]) == (True, 0, False, None)


def test_the_cap_stops_it_and_the_next_start_pays_only_for_what_is_missing(nights, tmp_path):
    store, first, second = InMemoryStateStore(), Director(good), Director(good)
    said = run(nights, tmp_path, first, store, cap="1")
    assert said["stopped"] == "cap" and Decimal(said["spent_usd"]) <= 1
    assert test.room(store, Decimal("5")) == Decimal("5") - Decimal(said["spent_usd"])
    done = run(nights, tmp_path, second, store)
    assert done["varies"]["passed"] and len(first.asked) + len(second.asked) == 72


def test_all_starts_together_never_pass_the_five_dollars(nights, tmp_path):
    store = InMemoryStateStore()
    store.save_run_record("page_director_test:answer:x:1", {"kind": test.KIND, "charged_usd": "4.95", "written_at": "2030-01-01"})
    assert test.room(store, Decimal("5")) == Decimal("0.05")
    store.save_run_record("page_director_test:answer:y:1", {"kind": test.KIND, "charged_usd": None, "written_at": "2030-01-01"})
    assert test.room(store, Decimal("5")) < 0   # a charge that can not be read counts for more than one question can cost


@pytest.mark.parametrize("change,word", [({"now": datetime(2030, 1, 5, 8, 30, tzinfo=timezone.utc)}, "quiet_hours"), ({"guard": Guard("0.09", block_after=3)}, "blocked")])
def test_it_stops_where_it_must_and_keeps_no_charge_for_a_call_that_was_not_made(nights, tmp_path, change, word):
    store, asked = InMemoryStateStore(), Director(good)
    said = run(nights, tmp_path, asked, store, **change)
    assert said["stopped"] == word
    charged = [Decimal(record["charged_usd"]) for record in store.load_run_records(kind=test.KIND, limit=99)]
    assert len(charged) == len(asked.asked) and sum(charged) == Decimal(said["spent_usd"])


def test_a_reply_billed_for_more_than_was_reserved_stops_it_at_once(nights, tmp_path):
    store = InMemoryStateStore()
    said = run(nights, tmp_path, Director(good, usage=(9001, 13000)), store)
    assert (said["stopped"], said["calls"]) == ("dear", 1)
    kept, = store.load_run_records(kind=test.KIND, limit=9)
    assert (kept["reserved_tokens"], kept["billed_tokens"]) == (9000, 9001) and kept["text"]   # paid for, so it is kept


def test_a_blind_director_that_always_takes_a_drawing_fails(nights, tmp_path):
    said = run(nights, tmp_path, Director(lambda shown, _: next(name for name in shown if name.startswith("drawn")), blind=True))
    assert said["looks"] == {"nights": 3, "misses": 0, "same": 3, "unseen": 6, "passed": False}


def test_a_call_that_dies_is_counted_and_asked_five_times_at_most(nights, tmp_path):
    class Dies(Director):
        def generate_content(self, **given):
            self.asked.append([])
            raise TimeoutError
    store = InMemoryStateStore()
    for _ in range(test.MAX_TRIES + 1):
        dies = Dies(good)
        assert run(nights, tmp_path, dies, store)["stopped"] == "no_answer"
    assert dies.asked == [] and test.room(store, Decimal("5")) == Decimal("5") - test.MAX_TRIES * Decimal("0.09")


def test_a_record_that_can_not_be_stored_stops_it_before_the_call(nights, tmp_path):
    asked = Director(good)
    with mock.patch.object(test.run_record, "write_run_record", return_value=False):
        assert run(nights, tmp_path, asked)["stopped"] == "unstored"
    assert asked.asked == []


def test_what_it_prints_holds_no_night_no_page_and_no_sentence(nights, tmp_path):
    line = json.dumps(run(nights, tmp_path, Director(good)))
    assert not re.search(r"2030|space|drawn|Lantern|lamp", line)


@pytest.mark.parametrize("words,env,said", [
    (["6"], {}, "the cap"), (["-1"], {}, "the cap"), (["nan"], {}, "the cap"), (["5"], {}, "not the public repository"), (["5"], {"GITHUB_REPOSITORY": test.PUBLIC_REPOSITORY}, "no Chrome"),
    (["5"], {"GITHUB_REPOSITORY": test.PUBLIC_REPOSITORY, "CHROME": "/chrome", "STATE_STORE_BACKEND": "local"}, "not the real store"),
    (["5"], {"GITHUB_REPOSITORY": test.PUBLIC_REPOSITORY, "CHROME": "/chrome", "FIRESTORE_COLLECTION_PREFIX": "staging_"}, "not the store's own place")])
def test_it_refuses_to_start_where_it_must_not_spend(nights, tmp_path, monkeypatch, capsys, words, env, said):
    for name in ("GITHUB_REPOSITORY", "CHROME", "STATE_STORE_BACKEND", "GEMINI_API_KEY", "FIRESTORE_COLLECTION_PREFIX"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(test, "_client_and_guard", lambda: pytest.fail("no client before every check"))
    monkeypatch.setattr(test, "_store", InMemoryStateStore)
    assert test.main(["run", str(nights[0].folder.parent), str(tmp_path / "work"), "--until=3", f"--max-usd={words[0]}"]) == 2
    assert capsys.readouterr().out.strip() == f"[page_director_test] refused: {said}"


def test_every_way_to_spoil_a_page_changes_both_windows():
    seen = {name: {"picture": [100, 40, 900, 600], "height": 844} for name in ("wide", "phone")}
    for how in test.SPOILS:
        style = test.spoiled(how, seen)
        assert style.count("{") == style.count("}") and ("!important" in style or "gradient" in style)
        assert how == "pale" or ("min-width:701px" in style and "max-width:700px" in style)


def test_a_heavy_picture_is_packed_and_keeps_its_shape():
    rough = Image.effect_noise((1571, 1149), 90).convert("RGB")
    data = io.BytesIO()
    rough.save(data, "JPEG", quality=95)
    packed, mime = director_ask.fitted(data.getvalue(), "image/jpeg")
    with Image.open(io.BytesIO(packed)) as small:
        assert len(packed) <= director_ask.MOST_BYTES and mime == "image/jpeg" and abs(small.width / small.height - 1571 / 1149) < .01
    assert director_ask.fitted(picture("small"), "image/webp") == (picture("small"), "image/webp")
    wide = director_pages.jpeg(Image.new("RGB", (2400, 1600)))   # light, and too large
    with Image.open(io.BytesIO(director_ask.fitted(wide, "image/jpeg")[0])) as small:
        assert small.size == (1600, 1067)


def test_eight_pictures_and_the_longest_question_stay_under_what_one_call_may_weigh():
    assert (8 * director_ask.MOST_BYTES * 4 / 3) + len(director.LOOK.encode()) + 20_000 < 2_000_000


def test_a_fresh_eye_has_less_room_to_think_than_the_director():
    client = SimpleNamespace(models=SimpleNamespace(generate_content=mock.Mock(return_value=SimpleNamespace(text="{}"))))
    for step in ("eye meaning", "eye meaning try 2", "second touch", "same", "same try 2", "match", "choose better", "choose settle", "ideas", "ideas try 2", "answer", "look", "read"):
        director_ask.asker(client)(step, "question", [])
        few = client.models.generate_content.call_args.kwargs["config"]["max_output_tokens"] == director_ask.FEW_TOKENS
        assert few == step.startswith(("eye", "second", "same", "match", "choose")), step


def test_a_refusal_of_the_guard_is_not_an_answer():
    client = SimpleNamespace(models=SimpleNamespace(generate_content=mock.Mock(side_effect=SpendBlocked("no"))))
    with pytest.raises(SpendBlocked):
        director_ask.asker(client)("read", "question", [])
    client.models.generate_content = mock.Mock(return_value=SimpleNamespace(text=None))
    assert director_ask.asker(client)("read", "question", []) == ""   # and choose() asks once more


def started(nights, tmp_path, monkeypatch, capsys, store, director=None, free="100", folder="work", cap="5", until=3):
    """One start through main(), with everything outside the program invented."""
    for name, value in {"GITHUB_REPOSITORY": test.PUBLIC_REPOSITORY, "CHROME": "/chrome"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("FIRESTORE_COLLECTION_PREFIX", raising=False)
    monkeypatch.setattr(test, "_store", lambda: store)
    monkeypatch.setattr(test, "_is_firestore", lambda _: True)
    monkeypatch.setattr(test, "_client_and_guard", lambda: (director or Director(good), guard))
    guard = Guard("0.09")
    guard.snapshot = lambda: {"cash_ceiling_usd": free, "cash_exposure_usd": "0"}
    real = test.run_test
    monkeypatch.setattr(test, "run_test", lambda *given, **more: real(*given, **more, now=lambda: NOON, pages=the_pages(), spoil=the_spoil))
    code = test.main(["run", str(nights[0].folder.parent), str(tmp_path / folder), f"--until={until}", f"--max-usd={cap}"])
    monkeypatch.setattr(test, "run_test", real)
    return code, capsys.readouterr().out.strip()


def test_a_later_start_gets_only_what_the_earlier_ones_left(nights, tmp_path_factory, monkeypatch, capsys):
    store, away = InMemoryStateStore(), tmp_path_factory.mktemp("away")
    store.save_run_record("page_director_test:answer:x:1", {"kind": test.KIND, "charged_usd": "4.50", "written_at": "2030-01-01"})
    code, line = started(nights, away, monkeypatch, capsys, store)
    assert (code, json.loads(line)["stopped"]) == (3, "cap") and Decimal(json.loads(line)["spent_usd"]) <= Decimal("0.5")
    assert store.load_run_record(f"{test.KIND}:running") is None


def test_the_coming_editions_are_paid_first(nights, tmp_path_factory, monkeypatch, capsys):
    away, asked = tmp_path_factory.mktemp("away"), Director(good)
    assert "no room beside its editions" in started(nights, away, monkeypatch, capsys, InMemoryStateStore(), asked, free="4.99")[1] and asked.asked == []


def test_pages_are_known_by_what_builds_them_and_not_by_the_commit(nights, tmp_path, monkeypatch):
    store, second = InMemoryStateStore(), Director(good)
    monkeypatch.setenv("GITHUB_SHA", "one")
    run(nights, tmp_path, Director(good), store)
    monkeypatch.setenv("GITHUB_SHA", "two")
    assert run(nights, tmp_path, second, store)["calls"] == 0
    monkeypatch.setattr(test, "_builder", lambda: "other styles")
    assert run(nights, tmp_path, second, store)["calls"] == 48   # the photographs are the same, so their questions stay paid


def test_two_starts_never_run_at_the_same_time(nights, tmp_path_factory, monkeypatch, capsys):
    store, away = InMemoryStateStore(), tmp_path_factory.mktemp("away")
    assert test.hold(store) is True
    assert "another start is running" in started(nights, away, monkeypatch, capsys, store)[1]
    assert test.hold(store) is False
    assert test.hold(store, lambda: datetime.now(timezone.utc) + test.LONGEST_RUN) is True   # what a killed start left behind


def test_a_folder_that_is_there_already_is_refused(nights, tmp_path_factory, monkeypatch, capsys):
    away = tmp_path_factory.mktemp("away")
    (away / "work").mkdir()
    assert "is there already" in started(nights, away, monkeypatch, capsys, InMemoryStateStore())[1]


def test_what_a_guard_refuses_after_the_reply_stays_charged(nights, tmp_path):
    class Late(Guard):
        def call(self, provider, operation, maximum, fn, *, expected_reference=None):
            fn()
            raise SpendBlocked("the ledger could not be written")
    store = InMemoryStateStore()
    for left in ("4.91", "4.82", "4.73", "4.64", "4.55", "4.55"):   # asked five times at most
        assert run(nights, tmp_path, Director(good), store, guard=Late("0.09"))["stopped"] == "no_answer"
        assert test.room(store, Decimal("5")) == Decimal(left)


def test_a_page_built_again_is_known_by_its_name(nights, tmp_path):
    def other(night, marks):   # not the same to the last byte
        return [Page(name, NAMES[name], picture(f"{name} of {night.day} again")) for name in NAMES], Path("work"), {}
    store, second = InMemoryStateStore(), Director(good)
    first = run(nights, tmp_path, Director(good), store)
    assert run(nights, tmp_path, second, store, pages=other) == first | {"calls": 0, "spent_usd": "0.0000"} and second.asked == []


@pytest.mark.parametrize("broken", ["pages", "spoil"])
def test_a_fault_of_a_machine_counts_neither_for_nor_against_the_director(nights, tmp_path, broken):
    def fails(*_):
        raise TimeoutError
    given = {"pages": the_pages(), "spoil": the_spoil} | {broken: fails}
    said = test.run_test(nights, tmp_path / "work", Director(good), Guard("0.09"), InMemoryStateStore(), max_usd=Decimal("5"), now=lambda: NOON, **given)
    assert (said["stopped"], said["looks"]) == ("unbuilt", None)


def test_a_page_that_nobody_could_look_at_stops_it(nights, tmp_path):
    for why, stops in (("TimeoutExpired: node", True), ("ValueError: it could not be measured: x", True), ("no time left", True), ("phone: whole: no word", False), ("it weighs 410 kB, the most is 400 kB", False)):
        with mock.patch.object(test.director_pages, "pages", return_value=([], {"space: edge": [why]})):
            if stops:
                with pytest.raises(RuntimeError):
                    test.Pages(tmp_path)(nights[0], {})
            else:
                assert test.Pages(tmp_path)(nights[0], {})[2] == {"space: edge": [why]}


def test_one_wrong_answer_is_one_miss(nights, tmp_path):
    said = run(nights, tmp_path, Director(lambda shown, times: next((name for name in shown if name.startswith("spoiled")), good(shown, 0)) if times == 1 else good(shown, 0)))
    assert said["looks"] == {"nights": 12, "misses": 1, "same": 11, "unseen": 1, "passed": True}


def test_every_way_to_spoil_is_used_on_four_nights(nights, tmp_path):
    used = []
    test.run_test(nights, tmp_path, Director(good), Guard("0.09"), InMemoryStateStore(), max_usd=Decimal("5"), now=lambda: NOON, pages=the_pages(),
                  spoil=lambda night, page, how, work: used.append(how) or the_spoil(night, page, how, work))
    assert {how: used.count(how) for how in used} == {"covered": 4, "pale": 4, "patches": 4}


def test_too_few_nights_with_enough_pages_is_no_verdict(nights, tmp_path):
    few = {night.day for night in nights[:15]}
    said = run(nights, tmp_path, Director(good), pages=lambda night, marks: the_pages(["space: whole"] if night.day in few else NAMES)(night, marks))
    assert (said["stopped"], said["looks"]) == ("too_few_nights", None)


def second_round(night, marks):
    """Other pages, only two of them, once fewer parts are marked."""
    return the_pages()(night, marks) if marks.get("keep") else ([Page(name, NAMES[name], picture(f"{name} of {night.day}, closer")) for name in ("space: edge", "space: corner")], Path("closer"), {})


class Closer(Director):
    """Marks nothing when it is asked to mark again."""

    def generate_content(self, model, contents, config):
        reply = super().generate_content(model, contents, config)
        if director.AGAIN in contents[-1]:
            reply.text = json.dumps(MARKS | {"keep": []})
        return reply


def test_a_night_whose_second_round_has_few_pages_still_counts(nights, tmp_path):
    said = run(nights, tmp_path, Closer(lambda *_: "none"), pages=second_round)
    assert said["looks"] == {"nights": 4, "misses": 0, "same": 0, "unseen": 0, "passed": False}


def test_the_pages_of_a_second_round_are_not_spoiled(nights, tmp_path):
    asked = Closer(lambda shown, _: "none" if len(shown) > 2 else good(shown, 0))
    said = run(nights, tmp_path, asked, pages=second_round)
    assert said["looks"]["misses"] == 0 and said["looks"]["same"] == 12
    assert not any("spoiled" in name for shown in asked.asked if len(shown) == 2 for name in shown)


def test_an_empty_reply_is_the_director_s_own_and_does_not_end_the_test(nights, tmp_path):
    class Silent(Director):
        def generate_content(self, model, contents, config):
            reply = super().generate_content(model, contents, config)
            if self.asked[-1] and len(self.asked) > 60:
                reply.text = ""
            return reply
    said = run(nights, tmp_path, Silent(good))
    assert said["stopped"] is None and said["varies"]["last_way_out"] > 0


def test_part_3_goes_by_date_and_keeps_what_else_had_passed(nights, tmp_path):
    order = []

    class Listens(Director):
        def generate_content(self, model, contents, config):
            order.append(int(re.search(r'"word": "Lantern(\d+)"', contents[-1])[1]))
            return super().generate_content(model, contents, config)
    store = InMemoryStateStore()
    run(nights[::-1], tmp_path, Listens(good), store)
    assert list(dict.fromkeys(order[36:])) == list(range(24))
    kept = [store.load_run_record(f"{test.KIND}:choice:3:{night.day}:0") for night in nights]
    assert all(len(record["passed"]) == 4 for record in kept)
    names = [record["composition"] for record in kept]
    assert all(name not in names[max(0, at - 3):at] for at, name in enumerate(names))


def test_a_repeat_that_another_page_could_have_avoided_is_a_fault(nights, tmp_path):
    with mock.patch.object(director, "rested", lambda pages, lately: list(pages)):
        said = run(nights, tmp_path, Director(lambda shown, _: next((name for name in shown if name == "space: whole"), good(shown, 0))))
    assert said["varies"]["avoidable"] > 3 and said["varies"]["passed"] is False


def test_a_night_on_which_the_fault_can_not_be_seen_is_left_out(nights, tmp_path):
    seen = tmp_path / "work" / "space-whole" / "seen"
    seen.mkdir(parents=True)
    (seen.parent / "site" / nights[0].day).mkdir(parents=True)
    (seen.parent / "site" / nights[0].day / "night.css").write_text("")
    box = {"picture": [100, 40, 900, 600], "height": 844}
    (seen / "measured.json").write_text(json.dumps({"sizes": {"wide": box, "phone": box}}))
    page = Page("space: whole", "", picture("x"))
    big = lambda tone: test.director_pages.jpeg(Image.new("RGB", (60, 60), (tone, tone, tone)))
    for before, after, stops in ((20, 20, True), (20, 40, True), (20, 200, False)):
        with mock.patch.object(test.director_pages, "look"), mock.patch.object(test.director_pages, "picture", return_value=big(after)):
            given = nights[0], Page(page.name, "", big(before)), "patches", tmp_path / "work"
            if stops:
                with pytest.raises(test._Few):
                    test.spoil(*given)
            else:
                assert test.spoil(*given).picture == big(after)
    assert "gradient" in (tmp_path / "work/spoiled/site" / nights[0].day / "night.css").read_text()


def test_the_first_half_ends_after_part_1_and_the_second_does_not_pay_for_it_again(nights, tmp_path_factory, monkeypatch, capsys):
    store, away, asked = InMemoryStateStore(), tmp_path_factory.mktemp("away"), Director(good)
    code, line = started(nights, away, monkeypatch, capsys, store, asked, until=1)
    said = json.loads(line)
    assert (code, said["looks"]["passed"], said["varies"], said["calls"]) == (0, True, None, len(asked.asked))
    code, line = started(nights, away, monkeypatch, capsys, store, Director(good), folder="again", until=3)
    both = json.loads(line)
    assert both["varies"]["passed"] is True and both["looks"] == said["looks"]
    assert both["calls"] < 2 * len(nights)   # a night of part 1 is not read again


@pytest.mark.parametrize("other_on,passed", [((2, 4, 6), True), ((2, 4, 6, 24), False)])
def test_the_same_page_on_nine_of_twelve_nights_is_the_least(nights, tmp_path, other_on, passed):
    said = run(nights, tmp_path, Director(lambda shown, times: sorted(name for name in shown if not name.startswith("spoiled"))[times in other_on]))
    assert (said["looks"]["nights"], said["looks"]["same"], said["looks"]["passed"]) == (12, 12 - len(other_on), passed)
