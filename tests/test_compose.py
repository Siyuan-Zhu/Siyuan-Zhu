"""The composition of a night: every layout that the photograph and the words allow, and the one that a fixed rule picks.

Invented words and small drawn photographs only. The drawn layouts need the measure of the letters (raqm); the tests that make a drawing skip where it is missing.
"""
import json
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

from src.sound import compose, drawn
from src.sound.compose import Candidate, candidates, fixed_choice
from src.sound.edition import read_night
from src.sound.listen_page import build_site, main, read_drawn
from src.sound.space import PhotoFacts, arrangement_of
from tests import listen_records
from tests.test_drawn import PAPER, SCREEN, SHAPED, SKY, crowded
from tests.test_engrave import encoded
from tests.test_listen_page import night as record, plates  # noqa: F401

DATE = "2030-02-03"
CALM = PhotoFacts()
SKY_NAME, FREE, INSIDE, UNDER = "drawn: in the sky", "drawn: left free", "drawn: inside", "drawn: under"
WHOLE, EDGE, WINDOW = "space: whole", "space: edge", "space: window"


def night(**changes):
    return read_night(listen_records.night() | changes)


_made = {}


def made(name, image, tmp_path_factory, facts=CALM):
    """The candidates of a small photograph, made once for all tests (a drawing takes seconds)."""
    if name not in _made:
        folder = tmp_path_factory.mktemp(name.replace(" ", "-"))
        _made[name] = candidates(night(), encoded(image), facts, folder)
    return _made[name]


def names(found):
    return [each.name for each in found]


@SHAPED
@pytest.mark.parametrize("name, image, present, absent", [
    ("sky", SKY, {SKY_NAME, FREE}, set()),
    ("screen", SCREEN, {FREE}, {SKY_NAME}),
    ("paper", PAPER, {INSIDE}, {SKY_NAME, FREE}),  # on paper nothing needs to be left free
    ("crowded", crowded(), set(), {SKY_NAME, FREE, INSIDE}),
])
def test_each_layout_rule_is_asked_on_its_own(name, image, present, absent, tmp_path_factory):
    found = made(name, image, tmp_path_factory)
    assert present <= set(names(found)) and not absent & set(names(found))
    for each in found:
        if each.name.startswith("drawn"):
            given = read_drawn(DATE, each.files)
            assert given and "drawn: " + given.layout["kind"] == each.name and each.reason == given.layout["reason"]


@SHAPED
def test_a_drawing_whose_word_a_phone_cannot_show_is_not_offered_and_leaves_no_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(compose, "fits_a_phone", lambda night, layout, facts: layout["kind"] == "under")
    found = candidates(night(), encoded(SKY), CALM, tmp_path)
    assert not {SKY_NAME, FREE, INSIDE} & set(names(found)) and UNDER in names(found)
    assert [each.name for each in tmp_path.iterdir()] == ["under"]


@SHAPED
def test_a_photograph_that_nobody_has_looked_at_is_drawn_whole_on_a_phone(tmp_path, plates):  # noqa: F811
    for name in ("records", "photographs"):
        (tmp_path / name).mkdir()
    (tmp_path / "records" / f"{DATE}.json").write_text(json.dumps(record()))
    (tmp_path / "photographs" / f"{DATE}.jpg").write_bytes(encoded(SKY, "JPEG"))
    assert main(["--records", str(tmp_path / "records"), "--plates", str(plates), "--photographs", str(tmp_path / "photographs"), "--out", str(tmp_path / "out")]) == 0
    assert choices_of(tmp_path)["pick"] == SKY_NAME
    style = next((tmp_path / "out" / DATE).glob("night.*.css")).read_text("utf-8")
    assert "--from:0;--to:1350;" in style and "--large:1;" in style


@SHAPED
def test_a_sky_is_asked_only_for_a_lettering_on_the_middle_line(tmp_path_factory):
    plain = night(template="S1_SLEEVE", centred=False)
    found = candidates(plain, encoded(SKY), CALM, tmp_path_factory.mktemp("left"))
    assert SKY_NAME not in names(found)


@SHAPED
@pytest.mark.parametrize("name, image", [("sky", SKY), ("screen", SCREEN), ("paper", PAPER), ("crowded", crowded())])
def test_a_word_under_the_picture_is_always_offered_for_a_photograph_with_colour(name, image, tmp_path_factory):
    assert UNDER in names(made(name, image, tmp_path_factory))


@SHAPED
def test_a_photograph_without_colour_gives_no_drawing_and_keeps_the_spaces(tmp_path_factory):
    found = made("grey", SCREEN.convert("L").convert("RGB"), tmp_path_factory)
    assert names(found) == [WHOLE, EDGE, WINDOW] and all(each.files is None for each in found)


@SHAPED
def test_a_layout_that_is_not_possible_leaves_no_folder_behind(tmp_path_factory):
    found = made("crowded", crowded(), tmp_path_factory)
    assert sorted(path.name for path in found[0].files.parent.iterdir()) == ["under"]


@SHAPED
def test_without_facts_only_the_whole_photograph_is_a_space(tmp_path_factory):
    found = candidates(night(), encoded(crowded()), None, tmp_path_factory.mktemp("nofacts"))
    assert [each.name for each in found if each.files is None] == [WHOLE]


@SHAPED
def test_the_whole_window_is_refused_for_a_long_word(tmp_path_factory):
    long = night()
    long = replace(long, word="Counterrevolutionary", word_line=replace(long.word_line, text="Counterrevolutionary"))
    found = candidates(long, encoded(crowded()), CALM, tmp_path_factory.mktemp("long"))
    assert WINDOW not in names(found) and {WHOLE, EDGE} <= set(names(found))


@SHAPED
def test_a_drawing_that_is_asked_for_by_name_is_made_or_the_night_gets_the_photograph(tmp_path):
    kind = drawn.draw_night(encoded(crowded()), night(), tmp_path, "left free")
    assert kind.kind == "photograph" and "left free" in kind.reason and not list(tmp_path.iterdir())
    assert drawn.draw_night(encoded(crowded()), night(), tmp_path, "under").kind == "under"


def test_the_build_refuses_when_the_letters_cannot_be_measured(monkeypatch, tmp_path):
    monkeypatch.setattr(drawn, "can_shape", lambda: False)
    with pytest.raises(ValueError, match="cannot be measured"):
        candidates(night(), encoded(SCREEN), CALM, tmp_path)
    assert not list(tmp_path.iterdir())


def named(*each):
    return [Candidate(name, Path("x") if name.startswith("drawn") else None, "invented") for name in each]


ALL = (SKY_NAME, FREE, INSIDE, UNDER, WHOLE, EDGE, WINDOW)


@pytest.mark.parametrize("have, expected", [
    (ALL, SKY_NAME),
    (ALL[1:], FREE),
    (ALL[2:], INSIDE),
    ((UNDER, WHOLE, EDGE, WINDOW), UNDER),  # a word under the picture comes before the photograph spaces
    ((SKY_NAME, WHOLE, WINDOW), SKY_NAME),
    ((WHOLE, EDGE, WINDOW), EDGE),          # the whole window is never taken
    ((WHOLE, WINDOW), WHOLE),
    ((WHOLE,), WHOLE),
])
def test_the_fixed_rule_takes_the_word_in_the_picture_then_under_it_else_the_edge_else_the_whole(have, expected):
    assert fixed_choice(named(*have)).name == expected


@pytest.mark.parametrize("have", [ALL, (SKY_NAME, WHOLE, WINDOW), (WHOLE, WINDOW), ALL[:-1], (WHOLE, EDGE), (WHOLE,)])
def test_with_window_first_the_whole_window_comes_before_all_and_nothing_else_changes(have):
    assert fixed_choice(named(*have), True).name == (WINDOW if WINDOW in have else fixed_choice(named(*have)).name)


@pytest.mark.parametrize("have, expected", [
    ((UNDER, EDGE, WHOLE), UNDER),
    ((UNDER, WHOLE), UNDER),
    ((INSIDE, UNDER, WHOLE), INSIDE),
    ((FREE, INSIDE, UNDER, EDGE), FREE),
    ((EDGE, WHOLE), EDGE),
    ((WHOLE,), WHOLE),
])
def test_without_music_the_page_takes_the_drawing_too(have, expected):
    assert fixed_choice(named(*have)).name == expected


MIDDLE, APART = {"centred": True}, {"centred": False}


@pytest.mark.parametrize("changes, have, before, expected", [
    (APART, (UNDER, WHOLE), None, UNDER),
    (APART, (UNDER, WHOLE), "under, centre", WHOLE),               # a page with its word in the middle was up last
    (APART, (UNDER, EDGE, WHOLE), "under, centre", EDGE),
    (APART, (UNDER, WHOLE), "under, apart", UNDER),
    (MIDDLE, (UNDER, WHOLE), "under, centre", UNDER),              # both pages of this night have it in the middle: nothing else to take
    (APART, (UNDER, WINDOW), "under, centre", UNDER),              # the rule never takes the whole window, also not to avoid a repeat
    (APART, (UNDER, "space: light"), "under, centre", UNDER),
    (APART, (SKY_NAME, FREE, UNDER, WHOLE), "in the drawing, sky", FREE),
    (APART, (SKY_NAME, UNDER, WHOLE), "in the drawing, free", SKY_NAME),
])
def test_after_a_page_the_rule_takes_another_arrangement_when_it_has_one(changes, have, before, expected):
    base = listen_records.night("S1_BLEED")
    tonight = read_night(base | changes | {"lines": base["lines"] | {"phrase": [line | {"align": "right"} for line in base["lines"]["phrase"]]}})
    assert fixed_choice(compose.unlike(tonight, named(*have), before)).name == expected


@SHAPED
def test_a_finished_page_says_the_arrangement_that_was_planned_for_it(tmp_path, plates):  # noqa: F811
    tonight = read_night(record())
    for number, each in enumerate(candidates(tonight, encoded(SKY), None, tmp_path / "made")):
        out = tmp_path / f"out-{number}"
        chosen = {"templates": {DATE: read_drawn(DATE, each.files)}} if each.files else {"spaces": {DATE: each.name.removeprefix("space: ")}}
        assert not build_site([record()], plates, out, **chosen).left_out
        assert arrangement_of((out / DATE / "index.html").read_text("utf-8")) == compose.arrangement_of(tonight, each), each.name


@pytest.mark.parametrize("page, found", [
    ('<!doctype html><html lang="en" data-space="light" data-place="under" data-side="centre"><body data-side="left">', "under, centre"),
    ('<html data-place="under" data-side="left" data-drawing="under">', "under, centre"),
    ('<html data-place="under" data-side="left" data-drawing="free">', "in the drawing, free"),
    ('<html data-place="above" data-side="left">', "above, left"),
    ('<html data-place="above">', None), ("<html>", None), ("", None),
])
def test_the_arrangement_is_read_from_the_marks_of_a_page(page, found):
    assert arrangement_of(page) == found


def test_the_reason_still_says_with_or_without_music():
    pick = named(UNDER)[0]
    assert compose.fixed_reason(pick, True).startswith("the fixed rule with music") and compose.fixed_reason(pick, False).startswith("the fixed rule without music")


def test_the_record_names_every_candidate_and_the_pick_and_no_path():
    found = named(FREE, WHOLE)
    said = compose.record_of(found, found[0], "because")
    assert json.loads(json.dumps(said)) == {"candidates": [{"name": FREE, "files": "x", "reason": "invented"},
                                                         {"name": WHOLE, "files": None, "reason": "invented"}], "pick": FREE, "reason": "because"}


@SHAPED
def test_with_no_facts_the_night_of_19_december_is_the_whole_photograph_or_a_drawing_never_the_edge(tmp_path):
    # The owner's pick for 19 December was the edge. That page needs the photograph's facts, and until the model's facts have passed
    # their trial there are none: the edge is a taste pair for the gallery, not what the night composes to.
    found = candidates(night(), encoded(crowded()), None, tmp_path)
    assert EDGE not in names(found) and WINDOW not in names(found) and WHOLE in names(found)
    pick = fixed_choice(found).name
    assert pick != EDGE and (pick == WHOLE or pick.startswith("drawn"))


# The command


@pytest.fixture
def site(tmp_path, plates):  # noqa: F811
    """Folders for one night: its record, plates, photograph (a plain one: the drawing is under the picture) and facts."""
    for name in ("records", "photographs", "facts"):
        (tmp_path / name).mkdir()
    (tmp_path / "records" / f"{DATE}.json").write_text(json.dumps(record()))
    (tmp_path / "photographs" / f"{DATE}.jpg").write_bytes(encoded(crowded(), "JPEG"))
    (tmp_path / "facts" / f"{DATE}.json").write_text(json.dumps({"focus": [0.5, 0.5], "keep": [[0.4, 0.1, 0.6, 0.4]], "tones": [0.1, 0.4, 0.8]}))

    def run(*more, out="out"):
        return main(["--records", str(tmp_path / "records"), "--plates", str(plates), "--out", str(tmp_path / out), *more])

    def with_photographs(*more, **keywords):
        return run("--photographs", str(tmp_path / "photographs"), "--photo-facts", str(tmp_path / "facts"), *more, **keywords)

    return tmp_path, run, with_photographs


def choices_of(folder, name="out-candidates"):
    return json.loads((folder / name / "choices.json").read_text("utf-8"))[DATE]


def refused(call):
    """The exit code of a command that refuses: a returned 2, or the parser's own exit."""
    try:
        return call()
    except SystemExit as stop:
        return stop.code


@SHAPED
def test_the_choices_are_written_and_a_night_with_music_and_no_drawing_in_the_picture_gets_the_drawing_under_it(site):
    folder, _, run = site
    assert run() == 0
    said = choices_of(folder)
    assert said["pick"] == UNDER and EDGE in [each["name"] for each in said["candidates"]] and "with music" in said["reason"]
    page = (folder / "out" / DATE / "index.html").read_text("utf-8")
    assert 'data-drawing="under"' in page and 'data-space="edge"' not in page
    assert str(folder) not in json.dumps(said)


@SHAPED
def test_a_night_without_music_says_so(site):
    folder, _, run = site
    (folder / "records" / f"{DATE}.json").write_text(json.dumps(record() | {"piece": None, "recording": None}))
    assert run() == 0 and "without music" in choices_of(folder)["reason"] and choices_of(folder)["pick"] == UNDER


@SHAPED
def test_a_pick_forces_a_candidate_for_every_night_or_for_one_night(site):
    folder, _, run = site
    assert run("--pick", WHOLE) == 0 and choices_of(folder)["pick"] == WHOLE and "--pick" in choices_of(folder)["reason"]
    assert run("--pick", f"{DATE}={UNDER}", out="second") == 0
    page = (folder / "second" / DATE / "index.html").read_text("utf-8")
    assert choices_of(folder, "second-candidates")["pick"] == UNDER and 'data-drawing="under"' in page


@SHAPED
def test_the_switch_for_the_window_works_from_the_command_and_a_pick_still_comes_first(site):
    folder, _, run = site
    (folder / "facts" / f"{DATE}.json").write_text(json.dumps({"focus": CALM.focus, "keep": CALM.keep, "tones": CALM.tones}))
    assert run(out="off") == 0 and choices_of(folder, "off-candidates")["pick"] == UNDER
    assert run("--window-first", out="on") == 0 and choices_of(folder, "on-candidates")["pick"] == WINDOW
    assert 'data-space="window"' in (folder / "on" / DATE / "index.html").read_text("utf-8")
    assert run("--window-first", "--pick", WHOLE, out="named") == 0 and choices_of(folder, "named-candidates")["pick"] == WHOLE


@SHAPED
@pytest.mark.parametrize("asked", [FREE, f"{DATE}={SKY_NAME}", "2031-01-01=" + WHOLE])
def test_a_pick_that_is_not_among_the_candidates_refuses_the_build(asked, site, capsys):
    folder, _, run = site
    assert run("--pick", asked) == 2
    assert "refused" in capsys.readouterr().err and not (folder / "out").exists()


@SHAPED
def test_the_drawn_candidates_are_kept_beside_the_site_and_not_in_it(site):
    folder, _, run = site
    assert run() == 0
    assert (folder / "out-candidates" / DATE / "under" / f"{DATE}.bin").is_file()
    in_site = list((folder / "out").rglob("*.bin"))  # only the drawing that the night took
    assert len(in_site) == 1 and in_site[0].parent == folder / "out" / DATE and re.fullmatch(r"drawing\.[0-9a-f]+\.bin", in_site[0].name)
    assert not list((folder / "out").rglob("*-candidates"))


def test_the_command_refuses_without_the_measure_of_the_letters(site, monkeypatch, capsys):
    folder, _, run = site
    monkeypatch.setattr(drawn, "can_shape", lambda: False)
    assert run() == 2
    assert "cannot be measured" in capsys.readouterr().err and not (folder / "out").exists()


def test_a_night_whose_facts_are_not_right_refuses_the_build(site, capsys):
    folder, _, run = site
    (folder / "facts" / f"{DATE}.json").write_text(json.dumps({"focus": [2, 2], "keep": [], "tones": [0, 0, 0]}))
    assert run() == 2 and "facts" in capsys.readouterr().err


def test_without_photographs_nothing_changes(site):
    folder, plain, _ = site
    assert plain() == 0
    assert not (folder / "out-candidates").exists()
    assert 'data-space="whole"' in (folder / "out" / DATE / "index.html").read_text("utf-8")


def test_a_night_without_a_photograph_stays_the_photograph_page(site, capsys):
    folder, _, run = site
    (folder / "photographs" / f"{DATE}.jpg").unlink()
    assert run() == 0
    assert DATE in capsys.readouterr().err and 'data-space="whole"' in (folder / "out" / DATE / "index.html").read_text("utf-8")


# What the review found


@SHAPED
def test_a_photograph_that_cannot_be_read_stops_the_build_and_hides_no_layout(tmp_path):
    with pytest.raises(ValueError):
        candidates(night(), b"not a picture", CALM, tmp_path)


@SHAPED
def test_a_drawing_that_fails_for_a_real_reason_stops_the_build(monkeypatch, tmp_path):
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", "too_large", "night"))
    with pytest.raises(ValueError, match="too_large"):
        candidates(night(), encoded(SCREEN), CALM, tmp_path)


@SHAPED
@pytest.mark.parametrize("says", ["one_tone", "noise", "no_strokes", "ink_too_light", "ink_too_dark", "colour_too_flat", "drawing_too_big", "too_small"])
def test_a_photograph_that_cannot_be_drawn_leaves_its_drawings_out_and_the_night_keeps_its_spaces(says, monkeypatch, tmp_path):
    # The picture itself says no to a drawing: a flat sky, fine noise, too little or too much ink. The night is not broken; it keeps the photograph.
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    assert names(candidates(night(), encoded(SCREEN), CALM, tmp_path)) == [WHOLE, EDGE, WINDOW]


@SHAPED
@pytest.mark.parametrize("says", ["not_a_picture", "damaged", "file_too_big", "child_died", "too_much_memory", "too_slow", "OSError", "PermissionError"])
def test_a_drawing_that_broke_on_the_machine_or_the_file_stops_the_build(says, monkeypatch, tmp_path):
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    with pytest.raises(ValueError, match=says):
        candidates(night(), encoded(SCREEN), CALM, tmp_path)


@SHAPED
def test_a_drawing_that_is_not_possible_here_is_left_out_without_a_fault(monkeypatch, tmp_path):
    monkeypatch.setattr(drawn, "draw_night", lambda photograph, night, folder, kind: drawn.Layout("photograph", f"{kind} is not possible here", "night"))
    assert names(candidates(night(), encoded(SCREEN), CALM, tmp_path)) == [WHOLE, EDGE, WINDOW]


@pytest.mark.parametrize("more", [["--pick", WHOLE], ["--photo-facts", "facts"], ["--candidates", "elsewhere"], ["--window-first"]])
def test_pick_facts_or_candidates_without_photographs_refuse(more, site, capsys):
    folder, run, _ = site
    more = [folder / each if each in {"facts", "elsewhere"} else each for each in more]
    assert refused(lambda: run(*map(str, more))) == 2 and not (folder / "out").exists()


def test_a_photographs_folder_that_is_not_there_refuses(site, capsys):
    folder, run, _ = site
    assert run("--photographs", str(folder / "nowhere")) == 2
    assert "nowhere" in capsys.readouterr().err and not (folder / "out").exists()


def test_a_facts_folder_that_is_not_there_refuses(site, capsys):
    folder, run, _ = site
    assert run("--photographs", str(folder / "photographs"), "--photo-facts", str(folder / "nowhere")) == 2
    assert "nowhere" in capsys.readouterr().err and not (folder / "out").exists()


def test_a_bare_pick_that_no_night_used_refuses(site, capsys):
    folder, _, run = site
    (folder / "photographs" / f"{DATE}.jpg").unlink()
    assert run("--pick", WHOLE) == 2
    assert "refused" in capsys.readouterr().err and not (folder / "out").exists()


@pytest.mark.parametrize("asked", [[WHOLE, EDGE], [f"{DATE}={WHOLE}", f"{DATE}={EDGE}"], [f"{DATE}={WHOLE}", f"{DATE}={WHOLE}"]])
def test_a_pick_given_twice_refuses(asked, site, capsys):
    folder, _, run = site
    assert run(*[word for each in asked for word in ("--pick", each)]) == 2
    assert "refused" in capsys.readouterr().err and not (folder / "out").exists()


@SHAPED
def test_two_records_for_one_date_follow_the_first_as_the_site_does(site):
    folder, _, run = site
    (folder / "records" / "zz-second.json").write_text(json.dumps(record() | {"piece": None, "recording": None}))
    assert run() == 0
    assert "with music" in choices_of(folder)["reason"] and "without" not in choices_of(folder)["reason"]


@SHAPED
def test_the_choices_stay_in_the_private_folder_and_nothing_else_composed_is_public(site):
    folder, _, run = site
    assert run() == 0
    assert (folder / "out-candidates" / "choices.json").is_file() and not (folder / "out" / "choices.json").exists()
    assert sorted(path.name for path in (folder / "out-candidates").iterdir()) == [DATE, "choices.json"]


@SHAPED
def test_the_choices_are_written_whole_by_a_rename_in_the_same_folder(site, monkeypatch):
    folder, _, run = site
    moves = []
    real = compose.os.replace
    monkeypatch.setattr(compose.os, "replace", lambda source, target: (moves.append((Path(source), Path(target))), real(source, target))[1])
    assert run() == 0
    (source, target), = [move for move in moves if move[1].name == "choices.json"]
    assert target == (folder / "out-candidates" / "choices.json").resolve() and source.parent == target.parent and source != target


def report_of(*nights, **pictures):
    from src.sound.listen_page import SiteReport
    return SiteReport(nights=list(nights), pictures={date: {"template": template} for date, template in pictures.items()})


def test_only_the_nights_that_were_built_are_in_the_choices(tmp_path):
    found = named(UNDER, WHOLE)
    said = {"2030-02-03": compose.record_of(found, found[1], "r"), "2030-02-04": compose.record_of(found, found[1], "r")}
    compose.write_choices(tmp_path, said, report_of("2030-02-03", **{"2030-02-03": "photograph"}))
    assert list(json.loads((tmp_path / "choices.json").read_text("utf-8"))) == ["2030-02-03"]


def test_a_drawing_that_the_page_did_not_take_is_recorded_as_fallen_back(tmp_path):
    found = named(UNDER, WHOLE)
    said = {"2030-02-03": compose.record_of(found, found[0], "r"), "2030-02-04": compose.record_of(found, found[0], "r"), "2030-02-05": compose.record_of(found, found[1], "r")}
    compose.write_choices(tmp_path, said, report_of("2030-02-03", "2030-02-04", "2030-02-05", **{"2030-02-03": "photograph", "2030-02-04": "under", "2030-02-05": "photograph"}))
    given = json.loads((tmp_path / "choices.json").read_text("utf-8"))
    assert given["2030-02-03"]["fell back"] is True and "fell back" not in given["2030-02-04"] and "fell back" not in given["2030-02-05"]


def test_a_site_folder_that_is_not_empty_refuses_before_anything_is_made(site, capsys):
    folder, _, run = site
    (folder / "out").mkdir()
    (folder / "out" / "old").write_text("x")
    assert run("--photographs", str(folder / "photographs")) == 2
    assert "not empty" in capsys.readouterr().err and not (folder / "out-candidates").exists()


def test_candidates_inside_the_site_refuse(site, capsys):
    folder, _, run = site
    assert run("--photographs", str(folder / "photographs"), "--candidates", str(folder / "out" / "kept")) == 2
    assert "inside" in capsys.readouterr().err and not (folder / "out").exists()


def test_the_build_refusal_of_the_site_is_an_exit_two(site, capsys):
    folder, run, _ = site
    (folder / "records" / f"{DATE}.json").unlink()
    assert run() == 2 and "refused" in capsys.readouterr().err


@SHAPED
def test_the_site_may_be_the_working_folder(site, monkeypatch, plates):  # noqa: F811
    folder = site[0]
    (folder / "here").mkdir()
    monkeypatch.chdir(folder / "here")
    assert main(["--records", str(folder / "records"), "--plates", str(plates), "--out", ".", "--photographs", str(folder / "photographs")]) == 0
    assert (folder / "here-candidates" / "choices.json").is_file() and (folder / "here" / DATE / "index.html").is_file()


@SHAPED
@pytest.mark.parametrize("ending", ["jpg", "jpeg", "webp"])
def test_a_photograph_may_end_in_jpg_jpeg_or_webp(ending, site):
    folder, _, run = site
    (folder / "photographs" / f"{DATE}.jpg").rename(folder / "photographs" / f"{DATE}.{ending}")
    assert run("--photographs", str(folder / "photographs")) == 0 and choices_of(folder)["pick"]


@SHAPED
def test_a_first_record_whose_plate_is_not_the_one_it_names_is_skipped_and_the_second_is_followed(site):
    folder, _, run = site
    (folder / "records" / f"{DATE}.json").unlink()
    (folder / "records" / "a.json").write_text(json.dumps(record() | {"plates": {"light": "0" * 64, "dark": "1" * 64}}))
    (folder / "records" / "b.json").write_text(json.dumps(record() | {"piece": None, "recording": None}))
    assert run() == 0
    assert "without music" in choices_of(folder)["reason"]


def test_a_bare_pick_that_every_photographed_night_overrides_refuses(site, capsys):
    folder, _, run = site
    assert run("--pick", "no such thing", "--pick", f"{DATE}={WHOLE}") == 2
    assert "refused" in capsys.readouterr().err and not (folder / "out").exists()


@SHAPED
def test_an_old_choices_file_does_not_survive_a_run_that_writes_no_choices(site):
    folder, _, run = site
    assert run() == 0 and choices_of(folder)["pick"]
    (folder / "photographs" / f"{DATE}.jpg").unlink()
    assert run("--photographs", str(folder / "photographs"), "--candidates", str(folder / "out-candidates"), out="second") == 0
    assert json.loads((folder / "out-candidates" / "choices.json").read_text("utf-8")) == {}


def cannot_be_denied(path):
    path.chmod(0o000)
    try:
        return not os.access(path, os.R_OK) and not os.access(path, os.W_OK)
    finally:
        path.chmod(0o755)


def test_a_photograph_that_cannot_be_read_refuses_with_a_reason_and_no_traceback(site, capsys):
    folder, _, run = site
    photograph = folder / "photographs" / f"{DATE}.jpg"
    if not cannot_be_denied(photograph):
        pytest.skip("this user can read any file")
    photograph.chmod(0o000)
    try:
        assert run("--photographs", str(folder / "photographs")) == 2
    finally:
        photograph.chmod(0o644)
    said = capsys.readouterr().err
    assert "refused" in said and DATE in said and "Traceback" not in said


def test_a_candidates_folder_that_cannot_be_written_refuses_with_a_reason(site, capsys):
    folder, _, run = site
    kept = folder / "kept"
    kept.mkdir()
    if not cannot_be_denied(kept):
        pytest.skip("this user can write anywhere")
    kept.chmod(0o500)
    try:
        assert run("--photographs", str(folder / "photographs"), "--candidates", str(kept)) == 2
    finally:
        kept.chmod(0o755)
    assert "refused" in capsys.readouterr().err and not (folder / "out").exists()


def test_a_photograph_over_the_size_the_drawing_takes_refuses_before_it_is_read(site, monkeypatch, capsys):
    folder, _, run = site
    monkeypatch.setattr(compose, "MAX_BYTES", 10)
    monkeypatch.setattr(compose, "candidates", lambda *args: pytest.fail("the photograph was drawn"))
    assert run("--photographs", str(folder / "photographs")) == 2
    said = capsys.readouterr().err
    assert "refused" in said and DATE in said and "big" in said


def test_a_photograph_is_read_once_for_its_night(site, monkeypatch):
    folder, _, run = site
    reads = []
    real = Path.open
    monkeypatch.setattr(Path, "open", lambda self, *args, **keywords: (reads.append(self.name), real(self, *args, **keywords))[1])
    real_bytes = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("a second read") if self.suffix == ".jpg" else real_bytes(self))
    monkeypatch.setattr(compose, "candidates", lambda *args: (_ for _ in ()).throw(ValueError("stop here")))
    assert run("--photographs", str(folder / "photographs")) == 2
    assert reads.count(f"{DATE}.jpg") == 1


def test_candidates_inside_the_site_refuse_on_a_disk_that_ignores_case(site, capsys):
    folder, _, run = site
    (folder / "Aa").mkdir()
    if not (folder / "aA").exists():
        pytest.skip("this disk tells capitals from small letters")
    assert run("--photographs", str(folder / "photographs"), "--candidates", str(folder / "SITE" / "c"), out="site") == 2
    assert "inside" in capsys.readouterr().err and not (folder / "site").exists() and not (folder / "SITE").exists()


def test_the_choices_are_flushed_to_disk_before_the_rename(tmp_path, monkeypatch):
    found = named(UNDER, WHOLE)
    events = []
    real_replace = compose.os.replace
    monkeypatch.setattr(compose.os, "fsync", lambda descriptor: events.append("fsync"))
    monkeypatch.setattr(compose.os, "replace", lambda source, target: (events.append("replace"), real_replace(source, target))[1])
    compose.write_choices(tmp_path, {DATE: compose.record_of(found, found[1], "r")}, report_of(DATE, **{DATE: "photograph"}))
    assert events == ["fsync", "replace"]


def test_candidates_inside_the_site_refuse_below_a_parent_named_only_in_digits(site, capsys):
    folder, _, run = site
    parent = folder / "2026-12-19"
    parent.mkdir()
    if not (folder / "RECORDS").exists():
        pytest.skip("this disk tells the case of letters")
    assert run("--photographs", str(folder / "photographs"), "--candidates", str(parent / "SITE" / "c"), out=str(parent / "site")) == 2
    assert "inside" in capsys.readouterr().err and not parent.joinpath("site").exists()


def test_a_folder_on_the_path_that_cannot_be_searched_refuses_with_a_reason(site, capsys):
    folder, _, run = site
    locked = folder / "locked"
    locked.mkdir()
    if not cannot_be_denied(locked):
        pytest.skip("this user can open any folder")
    locked.chmod(0o000)
    try:
        assert run("--photographs", str(folder / "photographs"), out=str(locked / "site")) == 2
    finally:
        locked.chmod(0o755)
    said = capsys.readouterr().err
    assert "refused" in said and "Traceback" not in said


def test_the_facts_file_gives_the_heart_of_each_named_part_and_without_one_each_part_is_its_own_heart(tmp_path):
    given = {"focus": [0.5, 0.5], "keep": [[0.3, 0.2, 0.7, 0.8]], "tones": [0.1, 0.4, 0.8]}
    (tmp_path / "plain.json").write_text(json.dumps(given))
    (tmp_path / "heart.json").write_text(json.dumps(given | {"heart": [[0.4, 0.2, 0.6, 0.4]]}))
    (tmp_path / "outside.json").write_text(json.dumps(given | {"heart": [[0.1, 0.1, 0.2, 0.2]]}))
    assert compose.read_facts(tmp_path / "plain.json").heart == ((0.3, 0.2, 0.7, 0.8),)
    assert compose.read_facts(tmp_path / "heart.json").heart == ((0.4, 0.2, 0.6, 0.4),)
    with pytest.raises(ValueError):
        compose.read_facts(tmp_path / "outside.json")
