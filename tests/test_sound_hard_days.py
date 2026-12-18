"""Hard days: no list of words or subjects stops the music, and no text of the posts changes the path. Fakes only."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from scripts.replay_music_choice import INVENTED_DAYS, INVENTED_PAIRS
from tests.test_replay_music_choice import living_for
from tests.test_sound_choice import reading, reply, run

ROOT = Path(__file__).resolve().parents[1]
# The only ways the night may end without a piece: the model's own judgement, the licence and track checks, money,
# and faults.
JUDGEMENT = {"nothing_unsaid", "no_title_fits", "none_fits"}
TRACK_CHECKS = {"none_passed_checks", "jamendo_unreachable", "gone", "licence", "length", "title_changed",
                "may_be_sung", "maker_name", "no_loudness", "track_recent", "maker_recent", "no_stream"}
MONEY = {"spend_refused", "month_limit", "call_limit", "record_unreadable"}
FAULTS = {"withdrawn", "reply_cut", "reply_unreadable", "quote_not_found", "living_not_found", "call_failed", "error",
          "archive_missing", "no_new_edition", "already_tried"}
ALLOWED = JUDGEMENT | TRACK_CHECKS | MONEY | FAULTS
# Fixed vocabularies of the reply shape, not of subjects.
SHAPES = {"KINDS", "CONFIDENCE", "SUNG_TAGS", "SINGER_GENDERS", "LOG_ONLY"}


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
