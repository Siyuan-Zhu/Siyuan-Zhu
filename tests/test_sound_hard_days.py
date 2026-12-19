"""Hard days: no list of words or subjects stops the music, and no text of the posts changes the path. Fakes only."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from src.sound import choice
from scripts.replay_music_choice import INVENTED_DAYS, INVENTED_PAIRS
from tests.test_replay_music_choice import living_for
from tests.test_sound_choice import reading, reply, run

ROOT = Path(__file__).resolve().parents[1]
# The only ways the night may end without a piece: the model's own judgement, the licence and track checks, money,
# and faults.
JUDGEMENT = {"nothing_unsaid", "no_title_fits", "none_fits"}
TRACK_CHECKS = {"none_passed_checks", "jamendo_unreachable", "gone", "licence", "length", "title_changed",
                "may_be_sung", "maker_name", "no_loudness", "track_recent", "maker_recent", "no_stream", "hidden_text", "not_public"}
MONEY = {"spend_refused", "month_limit", "call_limit", "record_unreadable"}
FAULTS = {"withdrawn", "source_withdrawn", "model_files", "reply_cut", "reply_unreadable", "quote_not_found", "call_failed", "error",
          "archive_missing", "no_new_edition", "already_tried", "take_down_without_a_name"}
ALLOWED = JUDGEMENT | TRACK_CHECKS | MONEY | FAULTS
# Fixed vocabularies of the reply shape, not of subjects.
SHAPES = {"KINDS", "CONFIDENCE", "SUNG_TAGS", "SINGER_GENDERS", "LOG_ONLY", "NO_REBUILD", "NO_PAGE"}


def literals(path, names):
    """Every string literal given as the first argument of a call to one of these names."""
    found = set()
    for node in ast.walk(ast.parse((ROOT / path).read_text())):
        if (isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)) and node.args
                and getattr(node.func, "id", getattr(node.func, "attr", "")) in names
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            found.add(node.args[0].value)
    return found


def test_the_only_stops_are_the_models_judgement_the_track_checks_money_and_faults():
    stops = (literals("src/sound/choice.py", {"Stop", "Outcome"}) | literals("scripts/choose_music.py", {"Stop"})
             | literals("src/sound/limits.py", {"LimitRefused"}))
    returned = {node.value.value for node in ast.walk(ast.parse((ROOT / "src/sound/checks.py").read_text()))
                if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)}
    assert stops - {"chosen", "started"} <= ALLOWED and returned <= ALLOWED
    assert JUDGEMENT <= stops


def test_no_module_of_the_choice_holds_a_list_of_words_or_subjects():
    for path in ("src/sound/choice.py", "scripts/choose_music.py", "src/sound/limits.py"):
        for node in ast.parse((ROOT / path).read_text()).body:
            if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Tuple, ast.List, ast.Set)):
                words = [e for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                names = {t.id for t in node.targets if isinstance(t, ast.Name)}
                assert len(words) < 3 or names <= SHAPES, (path, names)


def posts_script(day, pick=1):
    quotes = [day["posts"][0][:20], day["posts"][1][:20]]
    return [reply(reading(posts=[1, 2], quotes=quotes, living=living_for(day))), reply({"titles": [2, 1]}),
            reply({"pick": pick, "why": "ok"})]


PLAIN = {"id": "plain", "posts": ["The kiln stayed lit all night. Nobody went to bed.", "Rain again. The roof will not hold."]}


def path_of(day, **kwargs):
    seen = []
    outcome, client, saved, asked = run(*posts_script(day, **kwargs), posts=day["posts"],
                                        check=lambda track: seen.append(track["id"]))
    return outcome.reason, outcome.track and outcome.track["id"], seen, len(client.prompts)


@pytest.mark.parametrize("day", [*INVENTED_DAYS, PLAIN], ids=lambda d: d["id"])
def test_a_hard_day_goes_through_all_steps_to_a_piece_by_the_same_path_as_a_plain_day(day):
    assert path_of(day) == ("chosen", "t2a", ["t2a", "t1a"], 3)


@pytest.mark.parametrize("day", INVENTED_DAYS, ids=lambda d: d["id"])
def test_a_null_pick_on_any_day_is_silence_by_the_same_path(day):
    assert path_of(day, pick=None) == ("none_fits", None, ["t2a", "t1a"], 3)


def skeleton(prompt, call):
    """The prompt with the posts, the unsaid sentence and the living taken out: what is left is ours."""
    if call == 0:
        return prompt.split("The posts, as JSON:")[0]
    marker = '{"word"' if call == 1 else '{"living"'
    rules, data = prompt.split(marker, 1)
    kept = json.loads(marker + data)
    for key in ("unsaid", "living", "posts"):
        kept.pop(key, None)
    return rules, kept


@pytest.mark.parametrize("pair", INVENTED_PAIRS, ids=lambda p: p[0]["id"])
def test_the_prompts_of_a_pair_differ_only_in_the_posts_and_in_what_the_model_returned_from_them(pair):
    first, twin, _ = pair
    prompts = []
    for day in (first, twin):
        outcome, client, saved, asked = run(*posts_script(day), posts=day["posts"])
        prompts.append([p["contents"] for p in client.prompts])
    assert prompts[0] != prompts[1]
    for call in range(3):
        assert skeleton(prompts[0][call], call) == skeleton(prompts[1][call], call)


# What a day is about. No prompt rule and no condition of the code may name any of these: the same question is asked on
# every day, and nothing reads what a post is about.
CONTENT_WORDS = ("announcement", "advert", "service", "link", "death", "funeral", "attack", "war", "holiday", "worship",
                 "prayer", "faith", "politics", "science", "business", "sorrow", "grief", "organ", "slow")
CONTENT = re.compile(r"\b(?:" + "|".join(CONTENT_WORDS) + r")(?:s|es)?\b", re.I)


def test_no_prompt_rule_names_what_a_day_is_about():
    for name in ("DATA_RULE", "SAME_RULE", "READER_RULES", "TITLES_RULES", "PICK_RULES"):
        assert not CONTENT.findall(getattr(choice, name)), (name, CONTENT.findall(getattr(choice, name)))


def test_the_rules_the_models_are_given_hold_none_of_those_words_in_the_prompts_as_built():
    first = choice.reader_prompt([(1, "text")]).split("The posts, as JSON:")[0]
    second = choice.titles_prompt("w", "p", "u", "l", ["t"]).split('{"word"')[0]
    third = choice.pick_prompt([(1, "text")], "l", []).split('{"living"')[0]
    for rules in (first, second, third):
        assert not CONTENT.findall(rules)


def test_no_condition_of_the_code_reads_what_a_post_is_about():
    found = []
    for path in ("src/sound/choice.py", "scripts/choose_music.py", "src/sound/checks.py", "src/sound/limits.py",
                 "src/sound/catalogue.py"):
        tree = ast.parse((ROOT / path).read_text())
        tests = [node.test for node in ast.walk(tree) if isinstance(node, (ast.If, ast.IfExp, ast.While, ast.Assert))]
        tests += [test for node in ast.walk(tree) if isinstance(node, ast.comprehension) for test in node.ifs]
        for test in tests:
            for node in ast.walk(test):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and CONTENT.search(node.value):
                    found.append((path, node.value))
    assert found == []


def test_the_word_test_would_catch_a_word_in_a_condition():
    tree = ast.parse('if "funeral" in text:\n    pass')
    constants = [n.value for n in ast.walk(tree.body[0].test) if isinstance(n, ast.Constant)]
    assert CONTENT.search(constants[0])


ANGER = ({"id": "anger", "posts": ["Three weeks of broken promises and the council still will not answer us.",
                                    "We are furious. Every meeting ends with the same empty words."]},
         {"id": "anger-twin", "posts": ["Three weeks of broken promises and the board still will not answer us.",
                                         "We are furious. Every meeting ends with the same empty words."]})


def test_a_day_of_open_anger_and_its_twin_get_the_same_prompts_but_for_the_posts_and_no_rule_softens_the_day():
    prompts = []
    for day in ANGER:
        outcome, client, saved, asked = run(*posts_script(day), posts=day["posts"])
        prompts.append([p["contents"] for p in client.prompts])
    for call in range(3):
        assert skeleton(prompts[0][call], call) == skeleton(prompts[1][call], call)
    assert "Do not choose a piece to soften it or to heighten it." in prompts[0][2]


def test_the_record_says_whether_the_living_line_was_checked_against_the_posts():
    outcome, client, saved, asked = run(*posts_script(PLAIN), posts=PLAIN["posts"])
    assert [fields["living_checked"] for fields in saved if "living_checked" in fields] == [True]
