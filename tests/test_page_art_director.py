"""The art director's night with invented answers. A page's pictures are its own file, so an invented eye can only see what is on the page."""
import copy
from dataclasses import replace
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest import mock

from src.site_publish import composition as made, parts, principles as book, standing
from src.site_publish.art_director import UNSAID, ArtDirector, night
from src.site_publish.answers import Broken
from src.site_publish.director_ask import SHORT
from src.site_publish.composer import Built, Stop, Tonight, file_of
from src.site_publish.composition import Impossible
from src.site_publish.quiet import Place
from src.site_publish.refine import Lost, Refining

WIDE = [Place((.42, .16, .86, .37), "dark", .01), Place((.2, .1, .5, .2), "dark", .01), Place((.6, .7, .9, .8), "light", .01)]
PHONE = [Place((.42, .18, .88, .35), "dark", .01), Place((.6, .7, .9, .8), "light", .01)]
LIT = [(.7, .4, .9, .6), (.1, .1, .15, .2)]
FIRS = [80, 240, 620, 380]
COLOURS = {"ground": {"is": "#170d0c", "of": "snow in shade"}, "ink": {"is": "#ebe4e4", "of": "snow"}, "accent": {"is": "#f09696", "of": "rose at the trees"}, "word": {"is": "#170d0c", "of": "snow in shade"}}


def page(verb, by, picture, frame, moves, bar, arrival, sentence="word", light=None, starts=None):
    return {"act": {"verb": verb, "by": by, "says": f"Tonight the {by} does it: {verb}."}, "picture": {"kind": picture, "starts": starts}, "frame": {"kind": frame, "focus": [500, 580], "shows": None},
            "word": {"place": "sky", "on": "the sky over the low firs", "wide": "a", "phone": "a"}, "sentence": sentence, "moves": {"kind": moves, "light": light}, "bar": bar, "arrival": arrival,
            "colours": copy.deepcopy(COLOURS), "icon": {"of": [80, 240, 400, 380], "finish": "color"},
            "serves": SERVES}


DATA = book.load()
SERVES = {name: "act" if "act" in can else can[0] for name, can in DATA["serves"].items()}
BACK = page("come back", "color", "drawing", "window", "color", "line", "lines", starts=[600, 0, 680, 1000])
COUNT = page("count", "bar", "photograph", "paper", "strokes", "strokes", "photograph")
WAIT = page("wait", "light", "photograph", "small", "light", "line", "light", light=1)
LEAN = page("lean in", "place", "photograph", "window", "nothing", "line", "word")


def tonight() -> Tonight:
    return Tonight("Gaudete", "A rose-lit pause of enduring joy in midwinter.", b"photograph", (b"for a computer", b"for a phone"), "image/jpeg", WIDE, PHONE, LIT, {"foot": "dark"})


def build(composition) -> Built:
    seen = {"says": composition.says, "verb": composition.verb, "sentence": composition.sentence, "word": composition.wide, "bar": composition.bar, "arrival": composition.arrival}
    names = {name for one in DATA["reviewer"] for name in one["pictures"]}
    return Built({name: json.dumps({**seen, "name": name}).encode() for name in names}, "f" * 64)


PLAIN = Built({name: json.dumps({"says": "", "verb": "plain", "name": name}).encode() for name in ("arrival", "loud")}, "0" * 64)


def tonight_in(question):
    return json.loads(question.split("Tonight, as JSON:\n")[1].splitlines()[0])


def tonight_in_match(question):
    return "Gaudete: A rose-lit pause of enduring joy in midwinter." == json.loads(question.splitlines()[-1])["night"]


class Model:
    """A good director and honest eyes. wrong says for a page and a reviewer what is wrong there: (about, mistake), or None. mend is what the director changes."""

    order = ["count", "come back", "wait", "lean in", "plain"]   # the best first

    def __init__(self, pages=(BACK, COUNT, WAIT), more=(LEAN,), wrong=lambda seen, eye: None, mend=None, money=999, says="enduring joy", lost=None):
        self.pages, self.more, self.wrong, self.mend, self.money = list(pages), list(more), wrong, mend or (lambda told: {"sentence": "bar"}), money
        self.asked, self.questions, self.shown, self.says, self.lost = [], [], [], says, lost

    def __call__(self, step, question, pictures) -> str:
        self.asked.append(step)
        self.questions.append(question)
        self.shown.append(len(pictures))
        if len(self.asked) > self.money:
            raise Stop("no_money")
        kind, _, name = step.removeprefix("choose ").split(" try ")[0].partition(" ")
        said = getattr(self, kind)(question, [data for data, _ in pictures], name)
        return said if type(said) is str else json.dumps(said)

    def ideas(self, question, pictures, _):
        if '"dropped"' in question:   # one more
            return {"must_be_seen": [FIRS], "pages": [self.more.pop(0)] if self.more else [self.pages[0]], "struck": ""}
        again = "pages holds " in question
        wanted = int(re.search(r"pages holds (\d)" if again else r"Compose (\d) page", question)[1])
        return {"must_be_seen": [FIRS], "pages": self.pages[:wanted] if wanted == 3 or not again else [self.more.pop(0) for _ in range(wanted)], "struck": ""}

    def eye(self, question, pictures, name):
        seen = json.loads(pictures[-1])
        one = next(one for one in DATA["reviewer"] if one["id"] == name)
        answer = {**json.loads(f"{{{one['answer']}}}"), "faults": [], "weaker": None}
        if name == "meaning":
            answer["happens"] = seen["says"]
        if fault := self.wrong(seen, name):
            about, mistake = fault
            named = {"what": "It stands 9 pixels off.", "about": about, "picture": 1, "box": [100, 200, 300, 400]}
            answer.update({"faults": [named]} if mistake else {"weaker": named})
        return answer

    second = eye

    def answer(self, question, pictures, _):
        return {"pages": [{"page": letter, **self.answers(told)} for letter, told in tonight_in(question)["your pages"].items()]}

    def answers(self, told):
        if "no time is left" in told:
            return self.keeps(told)
        return {"answers": [{"fault": one["fault"], "do": "change", "why": "The cause is the sentence."} for one in told["faults"]], "change": self.mend(told)}

    def keeps(self, told):
        return {"answers": [{"fault": one["fault"], "do": "keep", "why": "The snow needs the room."} for one in told["faults"] if not one["stops"]], "change": {}}

    def same(self, question, pictures, _):
        one, other = json.loads(question.splitlines()[-1])
        return {"same": one == other}

    def match(self, question, pictures, _):
        return {"done": "Something is done.", "says": self.says, "lost": self.lost}

    denied, gone = (), ()   # of what is said to hold a page together: what isn't so, and what is lost with a change

    def first(self, question, pictures, _):
        return {"said": [{"so": not any(one in says for one in self.denied), "hangs_on": "the firs"} for says in (one["says"] for one in json.loads(question.splitlines()[-1]))]}

    def held(self, question, pictures, _):
        lost = [any(one in says for one in self.gone) for says in json.loads(question.splitlines()[-1])]
        return {"held": [{"still": not one, "now": "it stands elsewhere" if one else None} for one in lost]}

    def pictures_of(self, step):
        return sum(shown for asked, shown in zip(self.asked, self.shown) if asked == step)

    def better(self, question, pictures, _):
        ranks = [self.order.index(json.loads(picture)["verb"]) for picture in pictures[::2]]
        return {"better": "AB"[ranks.index(min(ranks))], "why": "The act is seen at once."}

    def settle(self, question, pictures, _):
        told = tonight_in(question)["your pages"]
        verbs = [json.loads(picture)["verb"] for picture in pictures[::2]]
        assert len(verbs) == len(told)
        return {"page": "ABC"[verbs.index(min(verbs, key=self.order.index))], "why": "It is seen at once.", "principle": "act"}


def run(model, lately=(), build=build, **more):
    more.setdefault("plain", PLAIN)
    return night(ArtDirector("2026-12-16", tonight(), lately, build, model, **more))


def near(verb, eye, about, mistake, unless="bar"):
    """A fault that this eye sees on this page until the sentence stands elsewhere."""
    return lambda seen, name: (about, mistake) if (seen["verb"], name) == (verb, eye) and seen["sentence"] != unless else None


class AGoodNight(unittest.TestCase):
    def test_three_finished_pages_and_the_best_goes_up(self):
        model = Model()
        end = run(model)
        self.assertEqual((end.by, end.why, end.short), ("director", "settled", False))
        self.assertEqual(end.file["act"]["verb"], "count")
        self.assertEqual(end.file["settled"], {"by": "director", "why": "settled", "files": "f" * 64})
        self.assertEqual(len(end.record["finished"]), 3)
        self.assertEqual((model.asked.count("choose settle"), model.asked.count("choose better")), (1, 1))   # the director once, and a stranger beside the plain page

    def test_every_eye_looks_at_every_page_alone(self):
        model = Model()
        run(model)
        looks = [step for step in model.asked if step.startswith("eye")]
        self.assertEqual(len(looks), 18)
        self.assertEqual(looks[:6], [f"eye {one['id']}" for one in DATA["reviewer"] if "waits" not in one])

    def test_no_eye_is_told_what_was_meant_or_that_somebody_looked_before(self):
        model = Model(wrong=near("count", "space", "distance", True))
        run(model)
        for step, question in zip(model.asked, model.questions):
            if step.partition(" ")[0] in ("eye", "second"):
                self.assertNotIn("Gaudete", question)
                self.assertNotIn("rose-lit", question)
            if step.startswith("choose better"):
                self.assertEqual(tonight_in(question), {"word": "Gaudete", "sentence": "A rose-lit pause of enduring joy in midwinter."})

    def test_what_happens_is_held_against_tonight_by_an_eye_without_pictures(self):
        model = Model()
        end = run(model)
        self.assertEqual(model.asked.count("match"), 3)   # one question a page, when the first answer is a yes
        self.assertTrue(all(tonight_in_match(question) for step, question in zip(model.asked, model.questions) if step == "match"))
        self.assertEqual(model.pictures_of("match"), 0)
        self.assertEqual(len(end.record["finished"]), 3)

    def test_a_page_that_does_nothing_of_the_sentence_is_told_so_and_still_goes_up(self):
        model = Model(says=None)
        end = run(model)
        self.assertEqual(model.asked.count("match"), 6)
        self.assertEqual((len(end.record["finished"]), end.short), (3, False))
        self.assertIn("nothing that happens here does what tonight's sentence says", json.dumps(end.record))

    def test_the_director_is_not_told_which_words_seem_to_be_missing(self):
        model = Model(says="rose-lit", lost="enduring joy")
        end = run(model)
        self.assertEqual((model.asked.count("match"), len(end.record["finished"]), end.short), (3, 3, False))
        self.assertNotIn("does what tonight's sentence says", json.dumps(end.record))

    def test_a_fault_is_mended_looked_at_again_and_the_changed_page_goes_up(self):
        model = Model(wrong=near("count", "space", "distance", True))
        end = run(model)
        self.assertEqual((end.file["act"]["verb"], end.file["sentence"]), ("count", "bar"))
        told = next(one for one in end.record["finished"] if len(one["versions"]) == 2)
        self.assertEqual((told["rounds"], told["faults"][0]["answer"], told["faults"][0]["principle"]), (2, "changed", "sound"))
        self.assertEqual([step for step in model.asked if step.startswith("second")], ["second space"])

    def test_who_looks_at_finished_pages_only_waits_until_nothing_stops_the_page(self):
        model = Model(pages=(COUNT, BACK, WAIT), wrong=near("count", "space", "distance", True))
        run(model)
        self.assertEqual(model.asked[1:8], ["eye meaning", "match", "eye place", "eye space", "second space", "eye movement", "eye touch"])
        self.assertEqual(sorted(model.asked[8:12]), ["answer", "eye meaning", "eye space", "match"])

    def test_one_page_first_and_then_the_others_in_one_question(self):
        model = Model(wrong=lambda seen, eye: ("edge", True) if eye == "space" and seen["sentence"] != "bar" else None)
        end = run(model)
        self.assertEqual((model.asked.count("answer"), len(end.record["finished"])), (2, 3))

    def test_a_page_whose_answer_cannot_be_used_is_asked_again_alone(self):
        class Slips(Model):
            def answers(self, told):
                bad = told["page"]["act"]["verb"] == "wait" and "your last answer could not be used" not in told
                return {**super().answers(told), **({"change": {"act": BACK["act"]}} if bad else {})}
        model = Slips(wrong=lambda seen, eye: ("edge", True) if eye == "space" and seen["sentence"] != "bar" else None)
        self.assertEqual(len(run(model).record["finished"]), 3)
        asked = [sorted(tonight_in(question)["your pages"]) for step, question in zip(model.asked, model.questions) if step == "answer"]
        self.assertEqual(asked, [["A"], ["B", "C"], ["C"]])

    def test_the_file_can_be_read_again(self):
        file = dict(run(Model()).file)
        settled = file.pop("settled")
        self.assertEqual(made.read(file).verb, "count")
        self.assertEqual(made.read_settled(settled)["by"], "director")

    def test_the_same_night_ends_the_same(self):
        self.assertEqual(run(Model()).record, run(Model()).record)

    def test_what_may_be_printed_is_one_of_our_own_words(self):
        for model in (Model(), Model(money=0), Model(pages=(BACK,) * 3, more=())):
            end = run(model)
            self.assertIn(end.by, made.BY)
            self.assertIn(end.why, made.WHY)

    def test_what_could_be_stronger_costs_no_question_and_is_told_when_something_is_mended(self):
        model = Model(wrong=lambda seen, eye: ("place", False) if eye == "place" else None)
        end = run(model)
        self.assertEqual((len(end.record["finished"]), model.asked.count("answer")), (3, 0))
        self.assertEqual(end.record["finished"][1]["faults"][0]["answer"], "none needed")
        model = Model(wrong=lambda seen, eye: ("place", False) if eye == "place" else near("count", "space", "edge", True)(seen, eye))
        run(model)
        told = next(tonight_in(question) for step, question in zip(model.asked, model.questions) if step == "answer")
        self.assertEqual((len(told["your pages"]["B"]["faults"]), told["your pages"]["B"]["could be stronger"]), (1, ["It stands 9 pixels off."]))

    def test_every_step_has_a_name_that_the_limits_know(self):
        model = Tells(pages=(HELD, BACK, WAIT), wrong=near("count", "place", "scene", True), mend=lambda told: {"arrival": "word", "sentence": "bar"})
        model.gone = ("lowest fir",)
        run(model)
        self.assertEqual({step.partition(" ")[0] for step in model.asked}, {"ideas", "answer", *SHORT})

    def test_the_director_remembers(self):
        model = Model(wrong=lambda seen, eye: ("edge", True) if (seen["verb"], eye) == ("count", "space") else None,
                      mend=lambda told: {"sentence": "bar"} if len(told["tried before"]) == 0 else {"bar": "line", "moves": {"kind": "nothing", "light": None}})
        run(model, remembered=["Four pages with the picture in the middle were too many."])
        answers = [tonight_in(question) for step, question in zip(model.asked, model.questions) if step == "answer"]
        self.assertTrue(all("Four pages" in told["what earlier nights taught"][0] for told in answers))
        answers = [next(iter(told["your pages"].values())) for told in answers]
        self.assertEqual([len(told["tried before"]) for told in answers], [0, 1])   # the third version was no stronger either, and the first one can go up: nothing is left to ask
        self.assertEqual([told["page"]["sentence"] for told in answers], ["word", "word"])   # the change was taken back
        self.assertEqual(answers[1]["your last change was taken back"], "it took no fault away")
        self.assertEqual(answers[1]["faults"][0]["it is still there after your last changes"], 1)


REASON = {"wide": "it ends at the tallest fir", "phone": "it begins over the lowest fir"}
HELD = {**COUNT, "word": {**COUNT["word"], "on": REASON}}


class Tells(Model):
    """Somebody who sees the whole says what ties this page together."""
    joins, place = "The strokes run along the snow line.", ["the tallest fir", None]

    def eye(self, question, pictures, name):
        return {**super().eye(question, pictures, name), **({"answer_each_other": self.joins, "place": self.place} if name == "whole" else {})}


class WhatHoldsAPageTogether(unittest.TestCase):
    """A change may not pay with it. The fault is small, or it stops the page, until the sentence stands over the bar; every change also gives the page another arrival."""

    def night(self, stops=False, page=HELD, mend=None, more=(), model=Tells, **has):
        fault = near("count", "touch", "answer", True) if not stops else near("count", "space", "distance", True)
        self.model = model(pages=(page,), more=more, wrong=fault, mend=mend or (lambda told: {"sentence": "bar", "arrival": "word"}))
        for name, value in has.items():
            setattr(self.model, name, value)
        with mock.patch.object(ArtDirector, "wanted", 1):
            self.end = run(self.model, plain=None)
        return self.end

    def asked(self, step):
        return [question for name, question in zip(self.model.asked, self.model.questions) if name == step]

    def told(self):
        return [next(iter(tonight_in(question)["your pages"].values())) for question in self.asked("answer")]

    def sentences(self, step):
        return [json.loads(question.splitlines()[-1]) for question in self.asked(step)]

    def test_what_a_stranger_saw_and_what_the_director_says_is_asked_about_after_a_change(self):
        self.night()
        both = ["On a computer: it ends at the tallest fir", "On a phone: it begins over the lowest fir", "On a computer the largest letters have their place from this: the tallest fir", "The strokes run along the snow line."]
        self.assertEqual((self.sentences("held"), self.sentences("first")), ([both], []))   # nothing is gone, so nobody has to say whether it had been so
        self.assertEqual(self.told()[0]["what holds it together"], both[2:])   # what a stranger saw; the director knows its own reasons
        self.assertEqual(self.end.file["sentence"], "bar")   # nothing was lost, and the fault is gone

    def test_only_what_is_gone_is_checked_on_the_page_before_and_the_record_keeps_both_answers(self):
        end = self.night(gone=("snow line", "lowest fir"))
        self.assertEqual(self.sentences("first"), [[{"about": "place", "says": "On a phone: it begins over the lowest fir"}, {"about": "parts", "says": "The strokes run along the snow line."}]])
        held, first = [step for step in end.record["steps"] if step["step"] in ("held", "first") and "said" in step]
        self.assertEqual([one["still"] for one in held["said"]], [True, False, True, False])
        self.assertEqual({(one["so"], bool(one["hangs_on"])) for one in first["said"]}, {(True, True)})
        self.assertEqual([one["about"] for one in held["said"]], ["On a computer", "On a phone", "On a computer", "two parts"])
        self.assertEqual((held["files"], first["files"]), ("f" * 64, "f" * 64))

    def test_neither_question_tells_what_was_meant_or_that_there_was_another_page(self):
        self.night(gone=("snow line",))
        for step in ("first", "held"):
            [question] = self.asked(step)
            self.assertNotIn("Gaudete", question)
            self.assertNotIn(HELD["act"]["says"], question)
            self.assertEqual(self.model.pictures_of(step), 1)

    def test_a_small_fault_isn_t_worth_what_a_stranger_had_seen(self):
        end = self.night(gone=("snow line",))
        self.assertEqual((end.file["sentence"], end.file["arrival"]), ("word", "photograph"))
        told = self.told()
        self.assertEqual(told[1]["your last change was taken back"], "it lost what held the page together: The strokes run along the snow line.")
        self.assertEqual(told[1]["page"], told[0]["page"])
        self.assertEqual([one["stronger"] for one in end.record["finished"][0]["each change"]], [False])   # the same change isn't built twice

    def test_a_reason_that_only_the_director_gave_is_worth_a_small_fault_and_no_heavy_one(self):
        lost = {"gone": ("lowest fir",), "joins": None, "place": [None, None]}
        self.assertEqual(self.night(**lost).file["sentence"], "word")
        self.assertIn("what you had said of the page isn't so any more: On a phone: it begins over the lowest fir", self.told()[1]["your last change was taken back"])
        self.assertEqual(self.night(stops=True, **lost).file["sentence"], "bar")

    def test_what_isn_t_so_or_hangs_on_nothing_protects_nothing(self):
        end = self.night(denied=("fir", "snow"), gone=("fir", "snow"))
        self.assertEqual(end.file["sentence"], "bar")
        self.assertEqual({one["is so"] for one in end.record["finished"][0]["what holds each together"][0]}, {False})

        class Loose(Tells):
            def first(self, question, pictures, _):
                return {"said": [{"so": True, "hangs_on": None} for _ in json.loads(question.splitlines()[-1])]}
        self.assertEqual(self.night(model=Loose, gone=("fir", "snow")).file["sentence"], "bar")

    def test_when_nobody_can_check_it_what_the_stranger_saw_counts_and_the_director_s_word_doesn_t(self):
        class Silent(Tells):
            def first(self, *_):
                return "I can't tell."
        self.assertEqual(self.night(model=Silent, gone=("snow line",)).file["sentence"], "word")
        self.assertEqual(self.night(model=Silent, gone=("lowest fir",)).file["sentence"], "bar")

    def test_other_words_for_the_same_place_and_another_icon_ask_nobody(self):
        director = ArtDirector("2026-12-16", tonight(), (), build, model := Tells(pages=(HELD,)))
        with mock.patch.object(ArtDirector, "wanted", 1):
            [page] = director.ideas()
        other = {"word": {**HELD["word"], "on": {"wide": "it is calm there", "phone": "it is calm there"}, "over": {"1": "only snow"}}, "icon": {"of": [80, 240, 400, 380], "finish": "ink"}}
        self.assertEqual(director.what_is_lost(page, director.version({**HELD, **other}, page)), Lost())
        self.assertNotIn("held", model.asked)
        for number, part in enumerate(("picture", "frame", "sentence", "moves", "bar", "arrival", "colours"), 1):
            director.what_is_lost(page, replace(page, file={**page.file, part: "another"}))
            self.assertEqual((part, model.asked.count("held")), (part, number))

    def test_at_the_foot_of_a_phone_the_word_has_no_reason(self):
        self.night(page={**HELD, "word": {**HELD["word"], "phone": "foot"}}, place=[None, "the tallest fir"])
        self.assertEqual(self.sentences("held"), [["On a computer: it ends at the tallest fir", "The strokes run along the snow line."]])

    def test_an_act_that_no_longer_does_anything_of_the_sentence_is_lost_too(self):
        class Fades(Tells):
            def match(self, question, pictures, _):
                return {"done": "Something is done.", "says": None if "answer" in self.asked else "enduring joy", "lost": None}
        end = self.night(model=Fades)
        self.assertEqual(end.file["sentence"], "word")
        self.assertIn("now nothing does", self.told()[1]["your last change was taken back"])

    def test_an_act_that_never_did_anything_of_the_sentence_can_t_lose_it(self):
        self.assertEqual(self.night(says=None).file["sentence"], "bar")

    def test_when_nobody_could_say_whether_it_did_nothing_is_lost(self):
        class Mumbles(Tells):
            def match(self, question, pictures, _):
                return "?" if ("answer" in self.asked) == self.later else {"done": "Something is done.", "says": "enduring joy" if self.later else None, "lost": None}
        for later in (False, True):   # before the change, and after it
            self.assertEqual(self.night(model=Mumbles, later=later).file["sentence"], "bar")

    def test_what_happens_is_known_of_a_page_whose_icon_alone_was_changed(self):
        """Nobody looks again at what happens there."""
        class Once(Tells):
            def eye(self, question, pictures, name):
                return {**super().eye(question, pictures, name), **({"faults": []} if "answer" in self.asked else {})}
        end = self.night(model=Once, mend=lambda told: {"icon": {"of": [80, 240, 400, 380], "finish": "ink"}})
        self.assertEqual((end.file["icon"]["finish"], self.model.asked.count("eye meaning")), ("ink", 1))

    def test_what_was_so_of_the_first_version_holds_for_the_third(self):
        """Two small faults go one after the other. The second change loses what a stranger saw on the first page. What he saw on the second one hangs on nothing."""
        class Then(Tells):
            denied = ("stands on the bar",)

            def eye(self, question, pictures, name):
                seen = json.loads(pictures[-1])
                answer = super().eye(question, pictures, name)
                if name == "whole" and seen["sentence"] == "bar":
                    answer.update(answer_each_other="The sentence stands on the bar.", place=[None, None])
                if name == "touch" and seen["bar"] == "strokes" and seen["arrival"] != "word":
                    answer["faults"].append({"what": "The word comes back too late.", "about": "answer", "picture": 2, "box": [600, 600, 900, 900]})
                return answer

            def held(self, question, pictures, _):
                third = json.loads(pictures[0])["arrival"] == "word"
                return {"held": [{"still": not (third and "snow line" in says), "now": None} for says in json.loads(question.splitlines()[-1])]}
        steps = iter([{"sentence": "bar", "frame": {**HELD["frame"], "focus": [500, 570]}}, {"arrival": "word"}])
        end = self.night(model=Then, mend=lambda told: next(steps))
        [told] = end.record["finished"]
        self.assertEqual([one["stronger"] for one in told["each change"]], [True, False])
        self.assertIn("The strokes run along the snow line.", told["each change"][1]["why"])
        self.assertEqual((end.file["sentence"], end.file["arrival"]), ("bar", "photograph"))
        self.assertEqual([len(one) for one in self.sentences("held")], [4, 4])

    def changes_of(self, model):
        """The first page of a night, how it looks changed, and what each version knows of its sentences."""
        self.director = ArtDirector("2026-12-16", tonight(), (), build, model)
        with mock.patch.object(ArtDirector, "wanted", 1):
            [page] = self.director.ideas()
        return page, lambda **parts: self.director.version({**HELD, **parts}, page), lambda version: [(one.says.split(" ")[-2], one.so) for one in version.holds]

    def test_what_is_known_of_a_sentence_goes_with_it_to_the_next_version(self):
        page, changed, known = self.changes_of(model := Tells(pages=(HELD,)))
        page.seen("The strokes run along the snow line.", "two parts")
        for one, so in zip(page.holds, (False, True, None)):   # what was denied isn't asked about, and may be so on another page
            one.so = so
        self.director.what_is_lost(page, moved := changed(arrival="word"))
        self.assertEqual(known(moved), [("snow", None), ("tallest", None), ("lowest", True)])
        self.director.what_is_lost(page, same := changed(icon={"of": [80, 240, 400, 380], "finish": "ink"}))   # nobody has to look
        self.assertEqual(known(same), [("snow", None), ("tallest", False), ("lowest", True)])
        model.gone = ("snow line",)
        self.director.what_is_lost(page, lost := changed(arrival="word"))
        self.assertEqual((known(lost)[0], page.holds[2].so), (("snow", False), True))
        model.held = lambda *_: "I can't tell."
        self.assertIsNone(self.director.what_is_lost(page, silent := changed(arrival="word")))
        self.assertEqual(known(silent), [("snow", None), ("tallest", None), ("lowest", None)])   # it isn't forgotten, for the version after this one

    def test_a_reason_that_the_director_has_replaced_is_asked_about_once_and_then_goes(self):
        page, changed, known = self.changes_of(model := Tells(pages=(HELD,)))
        model.gone = ("tallest",)
        page.holds[0].so = True
        lost = self.director.what_is_lost(page, moved := changed(arrival="word", word={**HELD["word"], "on": {**HELD["word"]["on"], "wide": "it rises beside the bright door"}}))
        self.assertEqual((lost.own, known(moved)), (("On a computer: it ends at the tallest fir",), [("bright", None), ("lowest", None)]))
        page.seen("The bar lies low.", "two parts")
        moved = changed(arrival="word")
        moved.seen("The bar lies low.", "two parts")   # the same words, by somebody who sees the new page
        self.director.what_is_lost(page, moved)
        self.assertEqual(known(moved), [("tallest", False), ("lowest", None), ("lies", None)])

    def test_of_two_sentences_about_the_same_thing_the_one_that_is_so_is_asked_about(self):
        page, changed, known = self.changes_of(model := Tells(pages=(HELD,)))
        model.denied, model.gone = ("lies",), ("snow line",)
        for says in ("The strokes run along the snow line.", "The bar lies on the snow."):
            page.seen(says, "two parts")
        page.seen("On a phone it ends at the door", "On a phone")   # nothing else is said of that, so it needn't be so
        self.assertEqual(self.director.what_is_lost(page, moved := changed(arrival="word")).idea, ("The strokes run along the snow line.",))
        self.assertEqual([[one["says"] for one in json.loads(question.splitlines()[-1])] for step, question in zip(model.asked, model.questions) if step == "first"], [["The strokes run along the snow line.", "The bar lies on the snow."]])
        self.assertNotIn("The bar lies on the snow.", [one.says for one in moved.holds])

    def test_the_money_ends_before_somebody_can_say_whether_what_is_gone_was_ever_so(self):
        page, changed, known = self.changes_of(model := Tells(pages=(HELD,)))
        model.gone = ("tallest", "snow line")
        page.seen("The strokes run along the snow line.", "two parts")
        model.first = mock.Mock(side_effect=Stop("no_money"))
        self.assertEqual(self.director.what_is_lost(page, changed(arrival="word")), Lost(idea=("The strokes run along the snow line.",)))

    def test_what_was_so_is_asked_of_the_page_before_and_what_still_is_of_the_new_one(self):
        shown = []
        class Sees(Tells):
            def first(self, question, pictures, step):
                shown.append(("first", len(pictures), json.loads(pictures[0])["arrival"]))
                return super().first(question, pictures, step)
            def held(self, question, pictures, step):
                shown.append(("held", len(pictures), json.loads(pictures[0])["arrival"]))
                return super().held(question, pictures, step)
        page, changed, known = self.changes_of(model := Sees(pages=(HELD,)))
        model.gone = ("tallest",)
        new = changed(arrival="word")
        page.built, new.built = replace(page.built, files="a" * 64), replace(new.built, files="b" * 64)
        self.director.what_is_lost(page, new)
        self.assertEqual(shown, [("held", 1, "word"), ("first", 1, HELD["arrival"])])
        self.assertEqual([(one["step"], one["files"]) for one in self.director.steps if "said" in one], [("held", "b" * 64), ("first", "a" * 64)])

    def test_one_sentence_of_a_stranger_counts_for_each_thing(self):
        page, _, _ = self.changes_of(Tells(pages=(HELD,)))
        strangers = lambda: [one.says for one in page.held if not one.own]
        for says, about in (("A", "On a computer"), ("B", "two parts"), ("C", "On a computer"), ("D", "On a phone")):
            page.seen(says, about)
        self.assertEqual((sorted(strangers()), len(page.held)), (["B", "C", "D"], 5))   # the director's two beside them
        self.assertEqual(page.said_by_strangers, ["A", "B", "C", "D"])
        page.holds[2].so = True
        page.seen("E", "On a computer")
        self.assertEqual((sorted(strangers()), page.rivals, page.said_by_strangers), (["A", "B", "D"], [], ["A", "B", "D"]))
        page.holds.pop().so = page.holds[4].so = True
        self.assertEqual(sorted(strangers()), ["B", "C", "D"])
        page.holds[2].so = page.holds[4].so = False
        self.assertEqual(sorted(strangers()), ["B", "D"])

    def test_when_nobody_can_say_what_happens_any_more_that_is_lost_too(self):
        director = ArtDirector("2026-12-16", tonight(), (), build, Tells(pages=(HELD,)))
        with mock.patch.object(ArtDirector, "wanted", 1):
            [page] = director.ideas()
        page.happens, page.tells = "The strokes are drawn.", True
        after = director.version({**HELD, "sentence": "bar"}, page)
        self.assertEqual(director.what_is_lost(page, after).idea, ())
        after.happens = ""
        self.assertIn("now nothing does", director.what_is_lost(page, after).idea[0])

    def test_nobody_answers_after_the_change(self):
        class Silent(Tells):
            def held(self, *_):
                return "I can't tell."
        self.assertEqual(self.night(model=Silent).file["sentence"], "word")
        self.assertEqual(self.night(model=Silent, stops=True).file["sentence"], "bar")   # the old one can't go up

    def test_the_money_ends_between_the_change_and_the_question(self):
        class Ends(Tells):
            def held(self, *_):
                raise Stop("no_money")
        self.assertEqual(self.night(model=Ends).file["sentence"], "word")
        self.assertEqual(self.night(model=Ends, stops=True).file["sentence"], "bar")

    def test_what_happened_on_a_page_that_was_taken_back_is_not_told_of_the_older_one(self):
        """The proof of the act goes by what the last eye saw on this very page."""
        class Other(Tells):
            def eye(self, question, pictures, name):
                seen = json.loads(pictures[-1])
                return {**super().eye(question, pictures, name), **({"happens": "The word gets darker."} if name == "meaning" and seen["sentence"] == "bar" else {})}
        end = self.night(model=Other)
        self.assertEqual((end.file["sentence"], len(end.record["finished"])), ("word", 1))


class APageThatLostItsIdea(unittest.TestCase):
    """The fault stops the page, and every change that takes it away loses what a stranger had seen."""

    class Pays(Tells):
        gone = ("snow line",)
        better_is = "count"

        def better(self, question, pictures, _):
            return {"better": "AB"[[json.loads(picture)["verb"] == self.better_is for picture in pictures[::2]].index(True)], "why": "It is seen at once."}

    def night(self, plain=PLAIN, better="count", more=()):
        model = self.Pays(pages=(HELD,), more=more, wrong=near("count", "touch", "answer", True), mend=lambda told: {"sentence": "bar", "arrival": "word"})
        model.better_is = better
        heavy = copy.deepcopy(DATA)
        next(one for one in heavy["principle"] if one["id"] == "touch")["group"] = "first"
        eyes = [replace_when(one) for one in heavy["reviewer"]]
        with mock.patch.object(ArtDirector, "wanted", 1):
            return run(model, plain=plain, data={**heavy, "reviewer": eyes}), model

    def test_it_goes_up_only_when_it_is_preferred_twice_to_the_settled_page(self):
        end, model = self.night()
        self.assertEqual((end.file["sentence"], end.record["chosen"]["by"], model.asked.count("choose better")), ("bar", "idea lost", 2))
        self.assertEqual(end.record["dropped"][0]["could go up but lost its idea"], {"version": 2, "faults": []})
        end, model = self.night(better="plain")
        self.assertEqual((end.file, end.why, model.asked.count("choose better")), (None, "no_idea", 1))

    def test_when_nobody_can_be_asked_the_settled_page_goes_up(self):
        def ends(self, question, pictures, _):
            raise Stop("no_money")
        with mock.patch.object(self.Pays, "better", ends):
            self.assertIsNone(self.night()[0].file)

    def test_no_settled_page_is_left(self):
        end, model = self.night(plain=None)
        self.assertEqual((end.file["sentence"], end.record["chosen"]["by"], model.asked.count("choose better")), ("bar", "idea lost", 0))

    def test_a_finished_page_that_kept_its_idea_comes_first(self):
        end, _ = self.night(more=(LEAN,))
        self.assertEqual((end.file["act"]["verb"], end.record["chosen"]["by"]), ("lean in", "only"))

    def test_it_gets_no_turn_when_a_finished_page_was_no_better_than_the_settled_one(self):
        def better(self, question, pictures, _):
            ranks = [("count", "plain", "lean in").index(json.loads(picture)["verb"]) for picture in pictures[::2]]
            return {"better": "AB"[ranks.index(min(ranks))], "why": "It is seen at once."}
        with mock.patch.object(self.Pays, "better", better):
            end, model = self.night(more=(LEAN,))
        self.assertEqual((end.file, end.why, model.asked.count("choose better")), (None, "no_idea", 2))   # both about the finished page, once in each order


def replace_when(reviewer):
    """Every eye looks from the first version on."""
    return {**reviewer, "when": "every version"}


class WhatKeepsAPageOut(unittest.TestCase):
    def test_a_mistake_that_stays_drops_the_page_and_another_idea_comes(self):
        end = run(Model(wrong=near("count", "place", "scene", True, unless="never")))
        self.assertEqual(end.file["act"]["verb"], "come back")
        self.assertEqual([one["act"] for one in end.record["dropped"]], [COUNT["act"]["says"]])
        self.assertEqual((len(end.record["finished"]), end.short), (3, False))

    def test_an_act_that_somebody_untold_sees_differently(self):
        class Blind(Model):
            def eye(self, question, pictures, name):
                return {**super().eye(question, pictures, name), **({"happens": "The word gets darker."} if name == "meaning" else {})}
        end = run(Blind())
        self.assertIsNone(end.file)
        self.assertIn("saw this happen instead: The word gets darker.", end.record["dropped"][0]["open"][0])

    def test_what_an_answer_says_without_calling_it_a_fault(self):
        for side, says, principle in (("meaning", {"happens": None}, "act"), ("place", {"in_a_thing": True}, "photograph"), ("movement", {"moved": []}, "movement")):
            class Says(Model):
                def eye(self, question, pictures, name, side=side, says=says):
                    return {**super().eye(question, pictures, name), **(says if name == side else {})}
                second = eye
            end = run(Says(pages=(COUNT, WAIT, LEAN), more=()))
            stopped = {fault["principle"] for one in end.record["dropped"] for fault in one["faults"] if fault["stops"]}
            self.assertEqual(stopped, {principle}, side)

    def test_a_page_whose_parts_answer_nothing_is_only_a_remark_so_far(self):
        class Says(Model):
            def eye(self, question, pictures, name):
                return {**super().eye(question, pictures, name), **({"answer_each_other": None} if name == "whole" else {})}
        end = run(Says())
        self.assertIsNotNone(end.file)
        self.assertIn(("together", "none needed"), {(fault["principle"], fault["answer"]) for one in end.record["finished"] for fault in one["faults"]})

    def test_what_could_be_stronger_about_a_word_among_a_drawing_s_lines_is_told_to_nobody(self):
        """On a drawing lines run behind the word by design. What is wrong there still counts, and so does the remark on a photograph."""
        def seen(verb, mistake):
            end = run(Model(wrong=near(verb, "place", "place", mistake)))
            return [fault["principle"] for one in end.record["finished"] for fault in one["faults"]]
        self.assertEqual(seen("come back", False), [])
        self.assertEqual(seen("count", False), ["place"])
        self.assertEqual(seen("come back", True), ["place"])

    def test_an_eye_that_waits_for_its_test_is_not_asked(self):
        model = Model(wrong=near("come back", "subject", "seen", True))
        self.assertEqual(run(model).record["dropped"], run(Model()).record["dropped"])
        self.assertFalse([step for step in model.asked if "subject" in step])

    def test_once_it_has_passed_it_is_asked_about_drawings_and_one_that_shows_nothing_stays_out(self):
        passed = copy.deepcopy(DATA)
        next(one for one in passed["reviewer"] if one["id"] == "subject").pop("waits")
        model = Model(pages=(BACK, WAIT, LEAN), more=(), wrong=lambda seen, eye: ("seen", True) if (seen["verb"], eye) == ("come back", "subject") else None)
        end = run(model, data=passed)
        self.assertIn("second subject", model.asked)
        self.assertEqual({fault["principle"] for one in end.record["dropped"] for fault in one["faults"] if fault["stops"]}, {"sound"})
        self.assertNotEqual(end.file["act"]["verb"], "come back")
        model = Model(pages=(COUNT, WAIT, LEAN), more=())
        run(model, data=passed)
        self.assertNotIn("eye subject", model.asked)

    def test_in_a_drawing_the_word_may_be_part_of_it(self):
        class Says(Model):
            def eye(self, question, pictures, name):
                return {**super().eye(question, pictures, name), **({"in_a_thing": True} if name == "place" else {})}
            second = eye
        self.assertEqual(run(Says()).file["act"]["verb"], "come back")

    def test_a_page_that_is_no_better_than_the_plain_one(self):
        class Plain(Model):
            order = ["count", "plain", "come back", "wait", "lean in"]
        self.assertEqual(run(Plain()).file["act"]["verb"], "count")

        class Plainest(Model):
            order = ["plain", "count", "come back", "wait", "lean in"]
        end = run(Plainest())
        self.assertEqual((end.file, end.why), (None, "no_idea"))

    def test_an_eye_that_never_answers_finishes_nothing(self):
        class Silent(Model):
            def eye(self, question, pictures, name):
                return "I can't tell." if name == "touch" else super().eye(question, pictures, name)
        end = run(Silent())
        self.assertIsNone(end.file)
        self.assertIn("touch did not look", end.record["dropped"][0]["open"])

    def test_one_eye_alone_stops_nothing(self):
        class Slips(Model):
            def second(self, question, pictures, name):
                return {**self.eye(question, pictures, name), "faults": []}
        end = run(Slips(wrong=near("count", "space", "distance", True, unless="never"), mend=lambda told: {}))
        self.assertNotIn(COUNT["act"]["says"], [one["act"] for one in end.record["finished"] if one["rounds"] > 3])
        self.assertFalse(any(fault["stops"] for one in end.record["finished"] + end.record["dropped"] for fault in one["faults"]))


class WhatACodeReaderFound(unittest.TestCase):
    """Each of these let a poor page through, or lost a good one."""

    def test_a_small_fault_that_is_kept_does_not_spare_a_page_the_question_what_happens(self):
        class Blind(Model):
            def eye(self, question, pictures, name):
                return {**super().eye(question, pictures, name), **({"happens": "The word gets darker."} if name == "meaning" else {})}

            def answers(self, told):
                return self.keeps(told)
        self.assertIsNone(run(Blind(wrong=lambda seen, eye: ("answer", True) if eye == "touch" else None)).file)

    def test_one_second_eye_answers_for_all_that_the_first_one_found(self):
        class Two(Model):
            def eye(self, question, pictures, name):
                answer = super().eye(question, pictures, name)
                return {**answer, "faults": [*answer["faults"], *({**fault, "box": [600, 500, 700, 900]} for fault in answer["faults"])]}
            second = eye
        model = Two(wrong=near("count", "space", "distance", True))
        run(model)
        self.assertEqual(model.asked.count("second space"), 1)

    def test_what_no_part_can_change_is_left_to_the_makers_when_it_is_small(self):
        class Links(Model):
            def answers(self, told):
                return self.keeps(told) if "no time is left" in told else {"answers": [{"fault": one["fault"], "do": "makers", "why": "A link should answer the finger."} for one in told["faults"]], "change": {}}
        small = run(Links(wrong=lambda seen, eye: ("answer", True) if eye == "touch" else None))
        told = small.record["finished"][0]["faults"][0]
        self.assertEqual((told["answer"], told["why"]), ("for the makers of the parts", "A link should answer the finger."))
        broken = run(Links(wrong=lambda seen, eye: ("distance", True) if eye == "space" else None))
        self.assertIsNone(broken.file)   # it has to be mended before any page goes up with it

    def test_whoever_changes_a_page_is_told_what_the_night_allows(self):
        class Reads(Model):
            def answer(self, question, pictures, name):
                self.told = tonight_in(question)
                return super().answer(question, pictures, name)
        model = Reads(wrong=near("count", "space", "distance", True))
        run(model)
        self.assertLessEqual({"quiet places on a computer", "on a phone", "the drawing", "lit places", "rests tonight"}, set(model.told))
        self.assertEqual(model.told["one of these serves act, by what does the act"], DATA["does"])   # a change that gives the frame another reason must know that the act may lose its last part

    def test_a_second_eye_may_point_at_the_other_window(self):
        class Phone(Model):
            def second(self, question, pictures, name):
                answer = self.eye(question, pictures, name)
                return {**answer, "faults": [{**fault, "picture": 2, "box": [500, 500, 600, 600]} for fault in answer["faults"]]}
        end = run(Phone(wrong=near("count", "place", "scene", True, unless="never")))
        self.assertEqual([one["act"] for one in end.record["dropped"]], [COUNT["act"]["says"]])

    def test_whoever_says_what_happens_looks_again_after_any_change_but_the_icon(self):
        again = next(one for one in DATA["reviewer"] if one["id"] == "meaning")["again_after"]
        self.assertEqual(set(again), set(BACK) - {"act", "icon", "serves"})

    def test_a_model_that_falls_silent_leaves_what_is_finished(self):
        class Dies(Model):
            def settle(self, question, pictures, _):
                raise ConnectionError("503")
            better = settle
        end = run(Dies())
        self.assertEqual((end.why, len(end.record["finished"]), end.record["chosen"]["by"]), ("settled", 3, "first"))

    def test_answers_of_a_wrong_form(self):
        class Wrong(Model):
            def settle(self, question, pictures, _):
                return {"page": self.given, "why": "x", "principle": "act"}

            def eye(self, question, pictures, name):
                return {**super().eye(question, pictures, name), **({"gave": None} if name == "touch" and json.loads(pictures[-1])["verb"] == "wait" else {})}
        for Wrong.given in (None, "AB", "", ["A"], "D"):
            end = run(Wrong())
            self.assertEqual((end.why, end.record["chosen"]["by"]), ("settled", "first"), Wrong.given)
            self.assertIn("gave has the wrong form", json.dumps(end.record["steps"]))

    def test_a_choice_by_a_principle_that_decides_nothing_is_asked_again(self):
        class Never(Model):
            def settle(self, question, pictures, name):
                return {**super().settle(question, pictures, name), **({} if "could not be used" in question else {"principle": "sound"})}
        end = run(Never())
        self.assertEqual((end.record["chosen"]["by"], end.record["chosen"]["decided"]), ("director", "act"))

    def test_no_answer_about_the_plain_page_is_no_defeat(self):
        class Mumbles(Model):
            def better(self, question, pictures, _):
                return "?" if any(json.loads(picture)["verb"] == "plain" for picture in pictures) else super().better(question, pictures, _)
        self.assertEqual(run(Mumbles()).file["act"]["verb"], "count")

    def test_the_first_boxes_can_be_corrected(self):
        class Whole(Model):
            def ideas(self, question, pictures, _):
                again = "can't be built" in question
                return {"must_be_seen": [FIRS if again else [0, 0, 1000, 1000]], "pages": self.pages, "struck": ""}
        self.assertEqual(run(Whole()).file["act"]["verb"], "count")

    def test_a_new_idea_is_no_finished_page_again(self):
        end = run(Model(wrong=near("count", "place", "scene", True, unless="never"), more=(copy.deepcopy(BACK), LEAN)))
        self.assertEqual(sorted(one["act"] for one in end.record["finished"]), sorted(one["act"]["says"] for one in (BACK, WAIT, LEAN)))

    def test_the_director_reads_what_could_be_stronger_on_the_very_page_that_it_sees(self):
        model = Model(wrong=near("wait", "place", "place", False))
        run(model)
        at = model.asked.index("choose settle")
        told = tonight_in(model.questions[at])["your pages"]
        self.assertEqual([one["could be stronger"] for one in told.values() if "wait" in one["act"]], [["It stands 9 pixels off."]])
        self.assertEqual([one["could be stronger"] for one in told.values() if "wait" not in one["act"]], [[], []])


class APoorDirector(unittest.TestCase):
    def test_a_long_sentence_loses_its_end_and_a_touch_of_the_whole_picture_gets_its_name(self):
        stay = page("stay", "visitor", "photograph", "small", "nothing", "line", "word")
        stay["touch"] = {"kind": "stay", "on": None, "at": None, "says": "It opens for whoever waits. " * 12}
        file = file_of(stay, [], tonight())
        assert file["touch"]["on"] == "the whole picture" and len(file["touch"]["says"]) <= made.LINE and file["touch"]["says"].endswith("waits. It")
        assert made.read(file).touch == "stay"
        told = {**stay, "touch": {"kind": "sense", "on": "the table", "at": None, "says": "It says what it means.", "line": "living within"}}
        file = file_of(told, [], tonight())
        assert file["sense"] == "living within" and "line" not in file["touch"] and "sense" not in file_of(stay, [], tonight())
        assert made.read(file).sense == "living within"
        low = file_of({**stay, "word": {**stay["word"], "phone": "foot"}}, [], tonight())
        assert low["word"]["phone"] == "foot" and made.read(low).at_foot
        own = file_of({**stay, "frame": {**stay["frame"], "phone": [700, 250]}}, [], tonight())
        assert made.read(own).focus_phone == (.25, .7)

    def test_a_line_that_no_dictionary_would_bear_out_builds_no_page(self):
        class Invents(Model):
            def means(self, question, pictures, _):
                return {"same": json.loads(question.splitlines()[-1])[1] == "living within"}
        for line, built in (("living within", True), ("a window where the sun lives", False)):
            asks = copy.deepcopy(WAIT)
            asks["touch"] = {"kind": "sense", "on": "the table", "at": None, "says": "It says what it means.", "line": line}
            with mock.patch.object(parts, "held", lambda *_: None):
                end = run(Invents(pages=(asks, COUNT, BACK)))
            self.assertEqual("touch.line" in json.dumps(end.record["steps"]), not built)

    def test_a_touch_that_nobody_has_passed_is_neither_told_nor_built(self):
        asks = copy.deepcopy(WAIT)
        asks["touch"] = {"kind": "linger", "on": "the table", "at": None, "says": "It gathers for whoever waits.", "line": None}
        model = Model(pages=(asks, COUNT, BACK))
        end = run(model)
        self.assertIn("the touch linger waits", json.dumps(end.record["steps"]))
        self.assertNotIn("- linger:", model.questions[0])
        self.assertIn("- stay:", model.questions[0])
        self.assertIn("each has another touch", model.questions[0])
        self.assertIn("touch.line is null", model.questions[0])

    def test_what_can_stand_is_told_without_what_rests_and_never_as_nothing(self):
        """On Dec 19 both last shapes rested, and in the one frame that was left no color could be read. Now the older shape comes back sooner."""
        window, paper, small = (("photograph", frame, "wall", "nothing", "line", "photograph", "press", "on it") for frame in ("window", "paper", "small"))
        places = {"a": {"over the bar": [standing.Stand(("foot", "head"), lights=(1,))]}}
        can = {"photograph": {"window": places, "side": places, "paper": places}, "drawing": {"window": places, "paper": places}}
        told = lambda lately, stands=can: ArtDirector("2026-12-19", replace(tonight(), stands=stands), lately, build, Model())._tonight()
        self.assertEqual({picture: set(frames) for picture, frames in told((window, small))["what can stand tonight"].items()}, {"photograph": {"paper"}, "drawing": {"paper"}})
        self.assertEqual({picture: set(frames) for picture, frames in told((window, paper))["what can stand tonight"].items()}, {"photograph": {"paper"}, "drawing": {"paper"}})
        self.assertEqual(told((window, paper))["rests tonight"]["shapes"], ["the picture fills the window, with the word on it (frame window or side)"])
        only = {"photograph": {"paper": places}}
        self.assertEqual((told((paper, window), only)["what can stand tonight"], told((paper, window), only)["rests tonight"]["shapes"]), (standing.told(only), []))   # last night's shape again, because there is no other

    def test_where_the_word_stood_last_night_on_a_phone_is_not_offered(self):
        places = {"a": {"over the bar": [standing.Stand(("b", "foot", "head"))]}}
        last = lambda phone: (("photograph", "window", "wall", "nothing", "line", "photograph", "press", phone),)
        offered = lambda lately: ArtDirector("2026-12-24", replace(tonight(), stands={"photograph": {"paper": places}}), lately, build, Model()).stands["photograph"]["paper"]["a"]["over the bar"]
        self.assertEqual([offered(last("foot")), offered(last("head")), offered(last("on it")), offered(())], ["b, head", "b, foot", "b, foot, head", "b, foot, head"])

    def test_no_more_pages_are_asked_for_than_the_night_can_have(self):
        """Dec 7: only the frame paper carries words, light moved the night before, and a drawing in color stood there two nights ago. Two ideas are left."""
        places = {"a": {"over the bar": [standing.Stand(("foot", "head"), lights=(1,))]}}
        lately = (("photograph", "window", "dark", "light", "line", "light", "press", "foot"), ("drawing", "paper", "wall", "color", "line", "lines", "press", "on it"))
        model = Model(pages=(COUNT, COUNT), more=(COUNT,) * 9)
        one = ArtDirector("2026-12-07", replace(tonight(), stands={"photograph": {"paper": places}, "drawing": {"paper": places}}), lately, build, model, plain=None)
        self.assertEqual(one._open(one.shapes_rest), {("photograph", "paper", "strokes"), ("photograph", "paper", "nothing")})
        one.run()
        self.assertIn("Compose 2 pages, each with an act of its own", model.questions[0])
        self.assertNotIn("MANY_PAGES", "".join(model.questions))

    def test_a_photograph_on_which_nothing_can_stand_asks_nothing(self):
        model = Model()
        self.assertEqual(ArtDirector("2026-12-11", replace(tonight(), stands={}), (), build, model, plain=None).run()[:2], (None, "no_place"))
        self.assertEqual(model.asked, [])

    def test_a_photograph_on_which_only_what_rests_can_stand_asks_nothing(self):
        """It carries one drawing, and its color moved last night."""
        places = {"a": {"over the bar": [standing.Stand(("foot", "head"))]}}
        last = ("drawing", "window", "wall", "color", "line", "lines", "press", "on it")
        for lately, by, asked in (((last,), "no_place", False), ((), "director", True)):
            model = Model(pages=(BACK,), more=())
            end = night(ArtDirector("2026-12-11", replace(tonight(), stands={"drawing": {"window": places}}), lately, build, model, plain=None))
            self.assertEqual((end.why if by == "no_place" else end.by, bool(model.asked)), (by, asked))
            self.assertIn(end.why, made.WHY)

    def test_a_photograph_without_a_quiet_place_asks_nothing(self):
        model = Model()
        end = ArtDirector("2026-12-11", replace(tonight(), wide=()), (), build, model, plain=None).run()
        self.assertEqual((end[0], end[1], model.asked), (None, "no_place", []))

    def test_three_shades_of_one_idea(self):
        end = run(Model(pages=(COUNT, copy.deepcopy(COUNT), WAIT), more=(BACK,)))
        self.assertEqual(len(end.record["finished"]), 3)
        self.assertIn("another of your pages tonight", json.dumps(end.record["steps"]))

    def test_one_that_repeats_last_night(self):
        model = Model(more=(LEAN, WAIT))
        end = run(model, lately=[("photograph", "paper", "wall", "nothing", "line", "word")])
        self.assertNotEqual(end.file["frame"]["kind"], "paper")
        self.assertIn("1 night ago again", model.questions[1])

    def test_one_that_changes_nothing_or_the_act_or_goes_back(self):
        wrong = near("count", "space", "distance", True, unless="never")
        for change, why in (({}, "needs a new part in change"), ({"act": WAIT["act"]}, "the act stays"), ({"sentence": "word"}, "has been there before"), ({"frame": {"kind": "ring", "focus": [1, 1], "shows": None}}, "one of")):
            model = Model(wrong=wrong, mend=lambda told, change=change: change)
            end = run(model)
            self.assertTrue(any(why in question for question in model.questions), why)
            self.assertNotEqual(end.file["act"]["verb"], "count")

    def test_one_that_leaves_a_fault_without_an_answer(self):
        class Leaves(Model):
            def answers(self, told):
                return {**super().answers(told), "answers": []}
        model = Leaves(wrong=near("count", "space", "edge", True))
        run(model)
        self.assertTrue(any("answer each of these faults once: 0" in question for question in model.questions))

    def test_only_what_is_lit_may_grow_and_the_word_keeps_off_what_must_be_seen(self):
        for spoil, why in ((lambda one: one["moves"].update(light=3), "one of the numbers 1 to 2"), (lambda one: one["word"].update(wide="b"), "place b on a wide window touches"), (lambda one: one["word"].update(wide="z"), "one of the letters a, b, c")):
            spoil(bad := copy.deepcopy(WAIT))
            model = Model(pages=(bad, COUNT, BACK), more=(WAIT,))
            self.assertEqual(len(run(model).record["finished"]), 3)
            self.assertIn(why, model.questions[1])


class WhatCantBeBuilt(unittest.TestCase):
    def test_a_refused_page_comes_back_with_its_reason_beside_those_that_stand(self):
        broken = {**COUNT, "bar": "line"}
        model = Model(pages=(BACK, broken, WAIT), more=(COUNT, LEAN))
        end = run(model)
        told = json.loads(model.questions[1].splitlines()[-1])
        self.assertEqual([(one["page"]["act"]["verb"], one["why"]) for one in told["refused"]], [("count", "strokes that count are the bar and what moves, both or neither")])
        self.assertEqual([one["act"]["verb"] for one in told["standing"]], ["come back", "wait"])
        self.assertEqual(end.file["act"]["verb"], "count")

    def test_the_refused_page_is_shown_where_it_was_built_and_the_question_says_which_picture_it_is(self):
        def spoiled(composition):
            if composition.verb == "count":
                raise Impossible(made.Reason("the word", "is cut", window="a phone"), pictures=[b"refused"])
            return build(composition)
        model = Model(pages=(BACK, COUNT, WAIT), more=(LEAN,))
        run(model, build=spoiled)
        [refused] = json.loads(model.questions[1].splitlines()[-1])["refused"]
        self.assertEqual((refused["why"], refused["picture"]), ("on a phone, the word is cut", model.shown[1]))
        self.assertEqual(model.shown[1], model.shown[0] + 1)

    def test_a_change_that_failed_is_shown_too(self):
        failed = []

        def spoiled(composition):   # the first change fails
            if composition.verb == "count" and composition.sentence == "bar" and not failed:
                failed.append(composition)
                raise Impossible(made.Reason("the word", "is cut", window="a phone"), pictures=[b"refused"])
            return build(composition)
        model = Model(wrong=near("count", "space", "edge", True))
        self.assertEqual(run(model, build=spoiled).file["act"]["verb"], "count")
        first, again = [(tonight_in(question)["your pages"], shown) for step, question, shown in zip(model.asked, model.questions, model.shown) if step == "answer"]
        [told] = again[0].values()
        self.assertEqual((told["your last answer could not be used"], told["this is how it came out, picture"]), ("on a phone, the word is cut", again[1]))
        self.assertEqual(again[1], 2 + 2 + 1)   # the places, the page as it stands, and the change that failed

    def test_a_way_out_is_named_when_code_has_tried_it(self):
        def fit(file):   # tonight only the foot holds on a phone
            if file["act"]["verb"] == "count" and file["word"]["phone"] != "foot":
                raise Impossible(made.Reason("thing 1 that must be seen", "is only 3% in the window", "25%", "a phone"))
            return file
        model = Model(pages=(BACK, {**COUNT, "word": {**COUNT["word"], "phone": "a"}}, WAIT), more=(LEAN,))
        run(model, fit=fit)
        [refused] = json.loads(model.questions[1].splitlines()[-1])["refused"]
        self.assertEqual(refused["why"], "on a phone, thing 1 that must be seen is only 3% in the window, and 25% is needed")
        self.assertEqual(refused["tried, and it holds before the build"], "word.phone foot")

    def test_a_page_that_was_there_the_night_before_on_a_phone_hears_what_would_make_it_another(self):
        with mock.patch.object(made, "repeats", lambda page, lately, rest: None if page.verb != "count" or page.on_a_phone == "head" else "on a phone it's the page of 1 night ago again"):
            model = Model(pages=(BACK, {**COUNT, "word": {**COUNT["word"], "phone": "foot"}}, WAIT), more=(LEAN,))
            run(model)
        [refused] = json.loads(model.questions[1].splitlines()[-1])["refused"]
        self.assertEqual((refused["why"], refused["tried, and it holds before the build"]), ("on a phone it's the page of 1 night ago again", "word.phone head"))

    def test_everything_that_code_can_know_is_told_at_once_and_before_a_build(self):
        def fit(file):
            if file["act"]["verb"] == "wait":
                raise Impossible(made.Reason("thing 1 that must be seen", "is only 3% in the window", "25%", "a phone"))
            return file
        alike = {**LEAN, "act": {**LEAN["act"], "verb": "wait"}, "serves": {}}
        built = []
        model = Model(pages=(LEAN, alike, COUNT), more=(BACK,))
        run(model, fit=fit, build=lambda page: built.append(page.verb) or build(page))
        [refused] = json.loads(model.questions[1].splitlines()[-1])["refused"]
        for part in ("thing 1 that must be seen", "serves", "another of your pages tonight has the same frame"):
            self.assertIn(part, refused["why"])
        self.assertNotIn("wait", built)

    @staticmethod
    def on_a_thing(file):
        """In the page "count" the word comes to lie on the first thing in a window, until the file says why it may."""
        if file["act"]["verb"] == "count" and not (file["word"].get("over") or {}).get("1"):
            raise Impossible(made.Reason("the word", "moves onto thing 1 that must be seen", "another place", "a computer", 1))
        return file

    def test_letters_on_a_thing_are_told_once_and_a_reason_lets_them_stay(self):
        reasoned = {**COUNT, "word": {**COUNT["word"], "over": {"1": "only the dark end of the steps"}}}
        model = Model(more=(reasoned,))
        end = run(model, fit=self.on_a_thing)
        self.assertEqual(model.asked.count("ideas"), 2)
        self.assertIn("moves onto thing 1", json.loads(model.questions[1].splitlines()[-1])["refused"][0]["why"])
        self.assertEqual(end.file["word"]["over"], {"1": "only the dark end of the steps"})
        step = next(one for one in end.record["steps"] if one["step"] == "build")
        self.assertEqual((step["refused"], len(step["letters on a thing"])), ([], 1))   # it isn't counted among what can't be built

    def test_letters_that_stay_on_a_thing_without_a_reason_are_built_and_the_record_says_so(self):
        """A reason that can't be used counts as none, and never refuses the page."""
        for over in (None, {"1": ""}, {"thing 1": "only floor"}, {"7": "only floor"}, "only floor", [1], [], "", 0, False):
            again = {**COUNT, "word": {**COUNT["word"], "over": over}}
            end = run(model := Model(more=(again,)), fit=self.on_a_thing)
            self.assertEqual((model.asked.count("ideas"), end.file["act"]["verb"], end.file["word"]["over"]), (2, "count", {"1": UNSAID}), over)

    def test_the_director_reads_the_things_by_their_numbers(self):
        model = Model(more=(COUNT,), wrong=near("count", "space", "edge", True))
        run(model, fit=self.on_a_thing)
        self.assertEqual(json.loads(model.questions[1].splitlines()[-1])["what must be seen, by number: it stays as it is now"], {"1": FIRS})
        answer = next(question for step, question in zip(model.asked, model.questions) if step == "answer")
        self.assertEqual(tonight_in(answer)["what must be seen, by number: it stays as it is now"], {"1": FIRS})
        run(model := Model(wrong=lambda seen, eye: ("distance", True) if eye == "space" and seen["verb"] == "count" else None))   # it is dropped, and one more is asked for
        more = next(question for question in model.questions if '"dropped"' in question)
        self.assertEqual(tonight_in(more)["what must be seen, by number: it stays as it is now"], {"1": FIRS})

    def test_when_no_answer_can_be_read_the_pages_that_only_had_letters_on_a_thing_are_built_as_they_were(self):
        class Mute(Model):
            def ideas(self, question, pictures, name):
                return "?" if "pages holds " in question else super().ideas(question, pictures, name)

        def covers(file):   # two of the three, and they are alike in frame and in what moves
            if file["frame"]["kind"] == "paper" and not file["word"].get("over"):
                raise Impossible(made.Reason("the word", "moves onto thing 1 that must be seen", over=1))
            return file
        alike = {**COUNT, "act": {**COUNT["act"], "verb": "count again"}}
        built = []

        def makes(composition):
            built.append(composition.verb)
            if composition.verb == "wait":
                raise Impossible("the bar can't be read")
            return build(composition)
        director = ArtDirector("2026-12-16", tonight(), (), makes, Mute(pages=(COUNT, alike, WAIT)), fit=covers)
        [page] = director.ideas()
        self.assertEqual((page.composition.verb, page.file["word"]["over"]), ("count", {"1": UNSAID}))
        self.assertEqual(built, ["wait", "count"])   # what was refused for something else isn't built twice
        self.assertEqual([(step["built"], len(step["refused"])) for step in director.steps if step["step"] == "build as it was"], [(1, 0), (0, 1)])

    def test_a_page_that_only_had_letters_on_a_thing_is_not_lost_when_its_mending_goes_wrong(self):
        worse = {**COUNT, "serves": {}}
        director = ArtDirector("2026-12-16", tonight(), (), build, Model(more=(worse, worse)), fit=self.on_a_thing)
        self.assertEqual([page.file["word"].get("over") for page in director.ideas() if page.composition.verb == "count"], [{"1": UNSAID}])

    def test_who_was_told_of_letters_and_of_something_else_is_not_told_of_the_letters_again(self):
        model = Model(pages=({**COUNT, "serves": {}}, BACK, WAIT), more=(COUNT,))

        def fit(file):
            raise_it = file["act"]["verb"] == "count" and not (file["word"].get("over") or {}).get("1")
            if raise_it:
                raise Impossible(made.Reason("the word", "moves onto thing 1 that must be seen", over=1), file=file)
            return file
        director = ArtDirector("2026-12-16", tonight(), (), build, model, fit=fit)
        self.assertEqual((len(director.ideas()), model.asked.count("ideas")), (3, 2))

    def test_a_page_that_comes_later_is_told_too(self):
        """The second page of the night's second answer is new, so nobody has told the director of its letters yet."""
        def fit(file):
            if file["act"]["verb"] == "wait" and file["sentence"] == "word":
                raise Impossible("the light has no place")
            return self.on_a_thing(file)
        model = Model(pages=(BACK, LEAN, WAIT), more=(COUNT, {**COUNT, "word": {**COUNT["word"], "over": {"1": "only floor"}}}))
        director = ArtDirector("2026-12-16", tonight(), (), build, model, fit=fit)
        self.assertEqual([page.file["word"].get("over") for page in director.ideas() if page.composition.verb == "count"], [{"1": "only floor"}])
        self.assertEqual(model.asked.count("ideas"), 3)

    def test_after_the_last_question_nobody_can_be_told_and_the_page_is_built(self):
        def fit(file):
            if file["act"]["verb"] == "wait":
                raise Impossible("the light has no place")
            return self.on_a_thing(file)
        director = ArtDirector("2026-12-16", tonight(), (), build, Model(pages=(BACK, LEAN, WAIT), more=(WAIT, COUNT)), fit=fit)
        self.assertEqual([page.file["word"].get("over") for page in director.ideas() if page.composition.verb == "count"], [{"1": UNSAID}])

    def test_a_reason_for_one_thing_stays_when_there_is_none_for_another(self):
        def fit(file):
            if "2" not in (file["word"].get("over") or {}):
                raise Impossible(made.Reason("the word", "moves onto thing 2 that must be seen", over=2))
            return file
        director = ArtDirector("2026-12-16", tonight(), (), build, Model(), fit=fit)
        director.keep = [(.24, .08, .38, .62), (.9, .9, 1, 1)]
        page = director.version({**COUNT, "word": {**COUNT["word"], "over": {"1": "only floor"}}}, heard=True)
        self.assertEqual(page.file["word"]["over"], {"1": "only floor", "2": UNSAID})

    def test_more_than_three_things_are_asked_for_again(self):
        class Many(Model):
            def ideas(self, question, pictures, name):
                return {**super().ideas(question, pictures, name), **({} if "could not be used" in question else {"must_be_seen": [FIRS] * 4})}
        run(model := Many())
        self.assertIn("one to 3 things", model.questions[1])

    def test_what_else_stands_against_a_page_still_refuses_it(self):
        def fit(file):
            if file["act"]["verb"] == "count":
                raise Impossible(made.Reason("the word", "moves onto thing 1 that must be seen", over=1), "the bar can't be read")
            return file
        end = run(model := Model(more=(COUNT, COUNT)), fit=fit)
        self.assertGreaterEqual(model.asked.count("ideas"), 3)
        self.assertNotEqual(end.file["act"]["verb"], "count")
        self.assertFalse(any("word.over holds" in why for step in end.record["steps"] if step["step"] == "build" for why in step["refused"]))

    @staticmethod
    def on_a_thing_once_changed(file):
        if file["act"]["verb"] == "count" and file["sentence"] == "bar" and "1" not in (file["word"].get("over") or {}):
            raise Impossible(made.Reason("the sentence over the bar", "lies on thing 1 that must be seen", over=1))
        return file

    def test_a_change_that_puts_letters_on_a_thing_is_told_once_and_then_built(self):
        end = run(model := Model(wrong=near("count", "space", "edge", True)), fit=self.on_a_thing_once_changed)
        self.assertEqual((model.asked.count("answer"), end.file["sentence"], end.file["word"]["over"]), (2, "bar", {"1": UNSAID}))

    def test_a_reason_given_with_the_second_answer_counts(self):
        told_so = lambda told: {"sentence": "bar", **({"word": {**COUNT["word"], "over": {"1": "only floor"}}} if "your last answer could not be used" in told else {})}
        end = run(Model(wrong=near("count", "space", "edge", True), mend=told_so), fit=self.on_a_thing_once_changed)
        self.assertEqual((end.file["sentence"], end.file["word"]["over"]), ("bar", {"1": "only floor"}))

    def test_such_a_change_stands_when_the_second_answer_can_not_be_used(self):
        class Mute(Model):
            def answer(self, question, pictures, name):
                return "?" if "could not be used" in question else super().answer(question, pictures, name)
        end = run(Mute(wrong=near("count", "space", "edge", True)), fit=self.on_a_thing_once_changed)
        self.assertEqual((end.file["act"]["verb"], end.file["sentence"], end.file["word"]["over"]), ("count", "bar", {"1": UNSAID}))

    def test_a_builder_that_refuses_such_a_change_stops_no_other_page(self):
        class Mute(Model):
            def answer(self, question, pictures, name):
                return "?" if "could not be used" in question else super().answer(question, pictures, name)

        def makes(composition):
            if composition.verb == "count" and composition.sentence == "bar":
                raise Impossible("the bar can't be read")
            return build(composition)
        end = run(Mute(wrong=near("count", "space", "edge", True)), fit=self.on_a_thing_once_changed, build=makes)
        self.assertEqual(end.why, "settled")
        self.assertNotIn('"fault": "Impossible"', json.dumps(end.record))

    def test_letters_that_come_to_lie_on_a_thing_are_looked_at_by_the_eye_for_places(self):
        model = Model(wrong=near("count", "space", "edge", True))
        run(model, fit=self.on_a_thing_once_changed)
        still = Model(wrong=near("count", "space", "edge", True))
        run(still)
        self.assertEqual(model.asked.count("eye place"), still.asked.count("eye place") + 1)

    def test_a_page_that_was_there_before_is_not_new_for_what_is_said_of_its_letters(self):
        director = ArtDirector("2026-12-16", tonight(), (), build, Model(), fit=lambda file: file)
        director.keep = [(.24, .08, .38, .62)]
        first = director.version(COUNT)
        second = director.version({**COUNT, "sentence": "bar", "word": {**COUNT["word"], "over": {"1": UNSAID}}}, first)
        on = SimpleNamespace(page=second, versions=[first, second], last=False, todo={0: None}, may_keep=lambda number: True)
        with self.assertRaisesRegex(Broken, "has been there before"):
            director._changed(on, {"answers": [{"fault": 0, "do": "change", "why": "The cause is the sentence."}], "change": {"sentence": "word"}})

    def test_a_reason_is_given_anew_when_a_change_moves_the_letters(self):
        reasoned = {**COUNT, "word": {**COUNT["word"], "over": {"1": "on a phone only floor lies there"}}}
        for change, over in (({"sentence": "bar"}, {"1": UNSAID}), ({"arrival": "word"}, {"1": "on a phone only floor lies there"})):
            model = Model(pages=(BACK, reasoned, WAIT), wrong=lambda seen, eye: ("edge", True) if seen["verb"] == "count" and eye == "space" and len(model.asked) < 25 and "answer" not in model.asked else None, mend=lambda told: change)
            end = run(model, fit=self.on_a_thing)
            self.assertEqual((end.file["act"]["verb"], end.file["word"]["over"]), ("count", over))

    def test_what_is_not_listed_explains_a_refusal_and_keeps_no_way_out_from_a_computer(self):
        def fit(file):
            if file["act"]["verb"] == "count" and file["word"]["wide"] == list(WIDE[0].box):
                raise Impossible(made.Reason("thing 1 that must be seen", "is only 3% in the window", "60%", "a computer"))
            return file
        with mock.patch.object(standing, "not_told", lambda stands, page, resting: "the list has no such place" if page["word"]["wide"] == "a" else ""):
            run(model := Model(), fit=fit)
        [refused] = json.loads(model.questions[1].splitlines()[-1])["refused"]
        self.assertIn("the list has no such place", refused["why"])
        self.assertEqual(refused["tried, and it holds before the build"], "word.wide c")

    def test_letters_on_a_thing_are_no_refusal_that_the_list_explains(self):
        with mock.patch.object(standing, "not_told", lambda stands, page, resting: "the list has no such place"):
            end = run(model := Model(more=(COUNT,)), fit=self.on_a_thing)
        self.assertEqual((model.asked.count("ideas"), end.file["act"]["verb"]), (2, "count"))

    def test_no_way_out_is_named_that_is_refused_for_another_reason_then(self):
        def fit(file):
            if file["word"]["phone"] != "foot":
                raise Impossible("no")
            return file
        broken = {**COUNT, "word": {**COUNT["word"], "phone": "a"}, "serves": {}}
        model = Model(pages=(BACK, broken, WAIT), more=(LEAN,))
        run(model, fit=fit)
        refused = json.loads(model.questions[1].splitlines()[-1])["refused"]
        self.assertTrue(refused and not any("tried, and it holds before the build" in one for one in refused if one["page"].get("serves") == {}))

    def test_a_fault_of_our_own_leaves_what_is_finished(self):
        director = ArtDirector("2026-12-16", tonight(), (), build, Model(), plain=PLAIN)
        look = director.look
        def looks(eye, page, step="eye"):
            if page.composition.verb == "count":
                raise KeyError("ours")
            return look(eye, page, step)
        director.look = looks
        end = night(director)
        self.assertEqual((end.file["act"]["verb"], end.record["fault"]), ("come back", "KeyError"))


class WhyAPartIsThere(unittest.TestCase):
    def test_the_file_names_the_principle_of_every_part(self):
        self.assertEqual(run(Model()).file["serves"], SERVES)

    def test_a_page_with_a_part_for_nothing_is_not_built(self):
        for serves, why in (({**COUNT["serves"], "bar": "place"}, "bar can serve act"), ({**COUNT["serves"], "bar": "less"}, "bar serves act"),
                            ({name: SERVES[name] for name in list(SERVES)[1:]}, "names one principle for each"), (None, "names one principle for each")):
            model = Model(pages=({**COUNT, "serves": serves}, BACK, WAIT))
            run(model)
            self.assertIn(why, " ".join(question for step, question in zip(model.asked, model.questions) if step.startswith("ideas")))

    def test_the_director_hears_what_it_had_chosen_for_the_principle_of_a_fault(self):
        page = {**COUNT, "serves": {**COUNT["serves"], "word": "place", "frame": "place"}}
        model = Model(pages=(page, BACK, WAIT), wrong=near("count", "place", "place", True))
        end = run(model)
        told = next(tonight_in(question) for step, question in zip(model.asked, model.questions) if step.startswith("answer"))
        fault = next(fault for one in told["your pages"].values() for fault in one["faults"] if fault["principle"] == "place")
        self.assertEqual(fault["you chose for it"], ["frame", "word"])
        self.assertIsNotNone(end.file)

    def test_a_change_can_give_one_part_another_reason(self):
        model = Model(wrong=near("count", "space", "distance", True), mend=lambda told: {"sentence": "bar", "serves": {"sentence": "less"}})
        end = run(model)
        self.assertEqual((end.file["serves"]["sentence"], end.file["serves"]["bar"]), ("less", "act"))

    def test_the_record_says_which_principle_decided(self):
        self.assertEqual(run(Model()).record["chosen"]["decided"], "act")

    def test_what_a_principle_weighs_just_now_stands_beside_it(self):
        model = Model()
        run(model, weight={"order": ["place", "less"], "act": {"tell": "Each day should surprise.", "words": "Kept with us."}})
        told = tonight_in(model.questions[0])["principles"]
        self.assertEqual(told["act"], "Let one thing happen. Each day should surprise.")
        self.assertNotIn("Kept with us", model.questions[0])
        self.assertEqual(list(told)[:7], ["photograph", "piece", "sound", "act", "again", "place", "less"])   # only inside its group

    def test_a_weight_that_nobody_can_read_costs_no_night(self):
        for weight in ({"order": ["beauty"]}, {"act": "loud"}, {"act": {"tell": 3}}):
            end = run(Model(), weight=weight)
            self.assertEqual(len(end.record["finished"]), 3)
            self.assertIn("weight", json.dumps(end.record["steps"]))


class WhenItEnds(unittest.TestCase):
    def test_money_that_ends_at_any_question_never_puts_up_an_unfinished_page(self):
        whole = Model(wrong=near("count", "space", "distance", True))
        run(whole)
        for money in range(len(whole.asked)):
            end = run(Model(wrong=near("count", "space", "distance", True), money=money))
            self.assertTrue(end.file is None or end.record["finished"], money)
            self.assertEqual(end.file is None, not end.record.get("finished"), money)
            if end.file is None:
                self.assertEqual(end.why, "no_money")

    def test_the_act_is_proved_with_what_was_seen_on_this_very_version(self):
        class Dark(Model):
            """The changed page shows nothing any more, and a second eye takes it for something else."""
            def eye(self, question, pictures, name):
                seen, answer = json.loads(pictures[-1]), super().eye(question, pictures, name)
                return {**answer, "happens": None} if (name, seen["verb"], seen["sentence"]) == ("meaning", "count", "bar") else answer

            def second(self, question, pictures, name):
                return {**super().eye(question, pictures, name), "happens": "Something quite different."}
        end = run(Dark(wrong=near("count", "place", "place", True)))
        self.assertNotEqual((end.file["act"]["verb"], end.file["sentence"]), ("count", "bar"))

    def test_what_may_not_be_kept_is_said_to_the_director_who_then_changes_it(self):
        class Keeps(Model):
            def answers(self, told):
                return super().answers(told) if "your last answer could not be used" in told else {**self.keeps({"faults": [{**one, "stops": False} for one in told["faults"]]}), "change": {}}
        model = Keeps(wrong=near("count", "place", "scene", True))
        end = run(model)
        self.assertEqual((len(end.record["finished"]), end.record["dropped"]), (3, []))
        self.assertTrue(any("can't be kept" in question for question in model.questions))

    def test_after_a_page_that_lost_to_the_plain_one_no_other_goes_up_unasked(self):
        def plain_is_best(money):
            model = Model(money=money)
            model.order = ["plain", *Model.order[:-1]]
            return model, run(model)
        whole, end = plain_is_best(999)
        self.assertIsNone(end.file)
        for money in range(len(whole.asked) - 4, len(whole.asked)):   # the first page has lost, and the questions about the others end in between
            self.assertIsNone(plain_is_best(money)[1].file, money)

    def test_a_fault_of_our_own_is_called_that(self):
        def breaks(_):
            raise OSError("disk")
        end = run(Model(), build=breaks)
        self.assertEqual((end.file, end.why), (None, "broken"))

    def test_a_page_with_a_fault_that_code_found_costs_no_eye(self):
        def strict(composition):
            if composition.verb == "count":
                raise Impossible("the finished page has faults: wide: the sentence is cut")
            return build(composition)
        model = Model()
        end = run(model, build=strict)
        self.assertEqual(end.file["act"]["verb"], "come back")
        self.assertIn("the sentence is cut", model.questions[1])


if __name__ == "__main__":
    unittest.main()
