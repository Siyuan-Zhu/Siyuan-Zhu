"""The composition of a night: every layout that the photograph and the words allow, and the one that a fixed rule picks.

Invented words and small drawn photographs only. The drawn layouts need the measure of the letters (raqm); the tests that make a drawing skip where it is missing.
"""
import json
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

from src.sound import compose, drawn, engrave, listen_page
from src.sound.compose import Candidate, candidates, fixed_choice
from src.sound.edition import read_night
from src.sound.listen_page import main, read_drawn
from src.sound.space import PhotoFacts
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


@pytest.mark.parametrize("have, music, expected", [
    (ALL, True, SKY_NAME),
    (ALL[1:], True, FREE),
    (ALL[2:], True, INSIDE),
    ((UNDER, WHOLE, EDGE, WINDOW), True, EDGE),  # a word under the picture is never taken
    ((UNDER, WHOLE, WINDOW), True, WHOLE),       # nor the whole window
    (ALL, False, EDGE),
    ((SKY_NAME, WHOLE, WINDOW), False, WHOLE),
    ((WHOLE,), True, WHOLE),
])
def test_the_fixed_rule_takes_the_first_that_puts_the_word_in_the_picture_with_music_else_the_edge_else_the_whole(have, music, expected):
    assert fixed_choice(named(*have), music).name == expected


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
    for music in (True, False):
        assert fixed_choice(found, music).name != EDGE
        assert fixed_choice(found, music).name == WHOLE or fixed_choice(found, music).name.startswith("drawn")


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
def test_the_choices_are_written_and_a_night_with_no_drawing_in_the_picture_gets_the_edge(site):
    folder, _, run = site
    assert run() == 0
    said = choices_of(folder)
    assert said["pick"] == EDGE and UNDER in [each["name"] for each in said["candidates"]] and "with music" in said["reason"]
    assert 'data-space="edge"' in (folder / "out" / DATE / "index.html").read_text("utf-8")
    assert str(folder) not in json.dumps(said)


@SHAPED
def test_a_night_without_music_says_so(site):
    folder, _, run = site
    (folder / "records" / f"{DATE}.json").write_text(json.dumps(record() | {"piece": None, "recording": None}))
    assert run() == 0 and "without music" in choices_of(folder)["reason"]


@SHAPED
def test_a_pick_forces_a_candidate_for_every_night_or_for_one_night(site):
    folder, _, run = site
    assert run("--pick", WHOLE) == 0 and choices_of(folder)["pick"] == WHOLE and "--pick" in choices_of(folder)["reason"]
    assert run("--pick", f"{DATE}={UNDER}", out="second") == 0
    page = (folder / "second" / DATE / "index.html").read_text("utf-8")
    assert choices_of(folder, "second-candidates")["pick"] == UNDER and 'data-drawing="under"' in page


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
    assert (folder / "out-candidates" / DATE / "under" / f"{DATE}.bin").is_file() and not list((folder / "out").rglob("*.bin"))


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
@pytest.mark.parametrize("says", sorted(compose.DRAWING_FAILED))
def test_a_photograph_that_cannot_be_drawn_leaves_its_drawings_out_and_the_night_keeps_its_spaces(says, monkeypatch, tmp_path):
    # The drawing step failed and the photograph is fine: the picture says no (a flat sky, fine noise, too little or too much ink), or the
    # drawing met a limit of its own (too slow, too much memory, the child died, a picture over the pixels it takes). The night keeps its spaces.
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    assert names(candidates(night(), encoded(SCREEN), CALM, tmp_path)) == [WHOLE, EDGE, WINDOW]


@SHAPED
@pytest.mark.parametrize("says", sorted(compose.DRAWING_FAILED))
def test_a_night_that_falls_back_says_so_with_the_reason(says, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    candidates(night(), encoded(SCREEN), CALM, tmp_path)
    said = capsys.readouterr().err.splitlines()
    assert said == [f"fallback: {night().date} drawing fell back to photograph, reason: {says}"]


@SHAPED
@pytest.mark.parametrize("says", sorted(compose.PHOTOGRAPH_BROKEN) + ["OSError", "PermissionError"])
def test_a_photograph_that_is_broken_or_a_fault_of_the_machine_stops_the_build(says, monkeypatch, tmp_path):
    # A broken file would be broken on a space layout too, and a reason that no set names is not guessed at: both stop the build.
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    with pytest.raises(ValueError, match=says):
        candidates(night(), encoded(SCREEN), CALM, tmp_path)


STOPPED = re.compile(r"stopped: ([a-z0-9_-]{1,40}) \S.*")


def stop_lines(capsys):
    """The lines of the error output, and the ones among them that tell why the build stopped."""
    lines = capsys.readouterr().err.splitlines()
    return lines, [line for line in lines if line.startswith("stopped:")]


@SHAPED
@pytest.mark.parametrize("says", sorted(compose.PHOTOGRAPH_BROKEN))
def test_a_broken_photograph_stops_the_build_with_one_last_line_that_says_why(says, site, monkeypatch, capsys):
    folder, _, run = site
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    assert run() == 2 and not (folder / "out").exists()
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0]
    assert STOPPED.fullmatch(stops[0]) and STOPPED.fullmatch(stops[0])[1] == says
    assert "the photograph file is broken" in stops[0]  # a broken photograph says so; an unnamed fault does not


@SHAPED
@pytest.mark.parametrize("says", sorted(compose.DRAWING_FAILED))
def test_a_drawing_that_failed_does_not_stop_the_build(says, site, monkeypatch, capsys):
    folder, _, run = site
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    assert run() == 0 and (folder / "out" / DATE / "index.html").is_file()
    lines, stops = stop_lines(capsys)
    assert not stops and f"fallback: {DATE} drawing fell back to photograph, reason: {says}" in lines


@SHAPED
def test_a_fault_that_no_set_names_stops_the_build_with_one_last_line(site, monkeypatch, capsys):
    folder, _, run = site
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", "OSError", "night"))
    assert run() == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])


@SHAPED
@pytest.mark.parametrize("more, code", [(["--pick", FREE], "pick_unknown"), (["--photo-facts", "nowhere"], "folder_missing")])
def test_every_other_refusal_of_the_composition_ends_with_one_line_that_says_why(more, code, site, capsys):
    folder, _, run = site
    assert run(*more) == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])[1] == code


def test_a_stop_that_the_letters_cause_ends_with_one_line_that_says_why(site, monkeypatch, capsys):
    monkeypatch.setattr(drawn, "can_shape", lambda: False)
    assert site[2]() == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])[1] == "no_raqm"


def test_a_site_that_cannot_be_written_ends_with_one_line_that_says_why(site, monkeypatch, capsys):
    def full_disk(*arguments, **keywords):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(listen_page, "build_site", full_disk)
    assert site[1]() == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])[1] == "site_unwritable"


def test_a_crash_in_the_composition_ends_with_one_line_that_says_where(site, monkeypatch, capsys):
    def crash(*arguments, **keywords):
        raise KeyError("night")

    monkeypatch.setattr(compose, "compose_nights", crash)
    assert site[2]() == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])[1] == "internal_keyerror"
    assert "Traceback" not in "\n".join(lines)


def test_a_crash_in_the_build_ends_with_one_line_that_says_where(site, monkeypatch, capsys):
    def crash(*arguments, **keywords):
        raise RuntimeError("the plate is gone")

    monkeypatch.setattr(listen_page, "build_site", crash)
    assert site[1]() == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])[1] == "internal_runtimeerror" and "the plate is gone" in stops[0]


@SHAPED
def test_a_crash_that_writes_the_choices_ends_with_one_line_that_says_where(site, monkeypatch, capsys):
    def crash(*arguments, **keywords):
        raise TypeError("not JSON")

    monkeypatch.setattr(compose, "write_choices", crash)
    assert site[2]() == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])[1] == "internal_typeerror"


def test_a_stop_with_no_words_still_says_why():
    assert listen_page.stopped_line("pick_unknown", "  ") == "stopped: pick_unknown pick_unknown"


def test_a_stop_with_a_second_line_in_its_words_is_still_one_line():
    assert listen_page.stopped_line("x", "the first\nstopped: other the second") == "stopped: x the first stopped: other the second"


def test_a_site_folder_that_is_not_empty_ends_with_one_line_that_says_why(site, capsys):
    folder, _, run = site
    (folder / "out").mkdir()
    (folder / "out" / "kept").write_text("x")
    assert run() == 2
    lines, stops = stop_lines(capsys)
    assert len(stops) == 1 and lines[-1] == stops[0] and STOPPED.fullmatch(stops[0])[1] == "output_not_empty"


@SHAPED
def test_a_drawing_that_is_not_possible_here_is_left_out_without_a_fault(monkeypatch, tmp_path):
    monkeypatch.setattr(drawn, "draw_night", lambda photograph, night, folder, kind, engraver=None: drawn.Layout("photograph", f"{kind} is not possible here", "night"))
    assert names(candidates(night(), encoded(SCREEN), CALM, tmp_path)) == [WHOLE, EDGE, WINDOW]


@pytest.mark.parametrize("more", [["--pick", WHOLE], ["--photo-facts", "facts"], ["--candidates", "elsewhere"]])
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


def counting(monkeypatch, behave=lambda longest: None):
    """Count the asks of the drawing step, with the real drawing behind them; behave(longest) may refuse first. The list holds each call's longest side."""
    calls, real = [], engrave.draw_photograph

    def draw(photograph, seconds=engrave.SECONDS, own=None, longest=None):
        calls.append(longest)
        behave(longest)
        return real(photograph, seconds, own, longest)

    monkeypatch.setattr(engrave, "draw_photograph", draw)
    return calls


def refuse_slow(longest):
    raise engrave.NoDrawing("too_slow")


def refuse_slow_at_full_size(longest):
    if longest is None:
        raise engrave.NoDrawing("too_slow")


@SHAPED
def test_a_night_is_engraved_once_however_many_drawn_layouts_pass(monkeypatch, tmp_path):
    calls = counting(monkeypatch)
    found = candidates(night(), encoded(SCREEN), CALM, tmp_path)
    assert len([each for each in found if each.files]) >= 2 and calls == [None]


@SHAPED
def test_each_layout_from_the_one_engraving_is_the_same_bytes_as_when_it_is_engraved_on_its_own(tmp_path):
    found = candidates(night(), encoded(SCREEN), CALM, tmp_path / "together")
    assert [each for each in found if each.files]
    for each in (each for each in found if each.files):
        alone = tmp_path / "alone" / each.files.name
        alone.mkdir(parents=True)
        assert drawn.draw_night(encoded(SCREEN), night(), alone, each.name.removeprefix("drawn: ")).kind == each.name.removeprefix("drawn: ")
        for together_file, alone_file in zip(drawn.drawn_files(str(night().date), each.files), drawn.drawn_files(str(night().date), alone)):
            assert together_file.read_bytes() == alone_file.read_bytes()


BIG = SCREEN.resize((3000, 2000))  # longer than the reduced size


@SHAPED
def test_a_drawing_that_is_too_slow_is_tried_once_more_at_a_reduced_size_and_the_night_falls_back(monkeypatch, tmp_path, capsys):
    calls = counting(monkeypatch, refuse_slow)
    assert names(candidates(night(), encoded(BIG), CALM, tmp_path)) == [WHOLE, EDGE, WINDOW]
    assert calls == [None, engrave.REDUCED]
    assert capsys.readouterr().err.splitlines() == [f"fallback: {night().date} drawing fell back to photograph, reason: too_slow"]


@SHAPED
def test_a_photograph_that_is_not_longer_than_the_reduced_size_is_not_asked_again(monkeypatch, tmp_path, capsys):
    calls = counting(monkeypatch, refuse_slow)
    assert names(candidates(night(), encoded(SCREEN), CALM, tmp_path)) == [WHOLE, EDGE, WINDOW]
    assert calls == [None]
    assert capsys.readouterr().err.splitlines() == [f"fallback: {night().date} drawing fell back to photograph, reason: too_slow"]


@SHAPED
def test_a_drawing_that_is_slow_only_at_full_size_is_made_by_the_retry(monkeypatch, tmp_path, capsys):
    calls = counting(monkeypatch, refuse_slow_at_full_size)
    found = candidates(night(), encoded(BIG), CALM, tmp_path)
    assert len([each for each in found if each.files]) >= 2 and calls == [None, engrave.REDUCED]
    assert not capsys.readouterr().err


@SHAPED
def test_a_build_with_a_drawing_that_is_always_slow_completes_with_one_reason_line(site, monkeypatch, capsys):
    folder, _, run = site
    calls = counting(monkeypatch, refuse_slow)
    assert run() == 0 and (folder / "out" / DATE / "index.html").is_file()
    lines = capsys.readouterr().err.splitlines()
    assert calls == [None]  # the photograph of the night is not longer than the reduced size
    assert [line for line in lines if line.startswith("fallback:")] == [f"fallback: {DATE} drawing fell back to photograph, reason: too_slow"]
    assert not [line for line in lines if line.startswith("stopped:")]


def test_the_summary_of_the_drawings_counts_the_nights_by_reason():
    said = compose.Composed(drawn=2, fell_back={"too_slow": 1, "child_died": 2}).summary()
    assert said == "drawings: 2 drawn, 3 fell back (child_died=2, too_slow=1)"


def test_the_summary_of_the_drawings_has_no_brackets_when_no_night_fell_back():
    assert compose.Composed(drawn=4).summary() == "drawings: 4 drawn, 0 fell back"
    assert compose.Composed().summary() == "drawings: 0 drawn, 0 fell back"


@SHAPED
def test_a_composed_build_says_how_many_drawings_were_made(site, capsys):
    _, _, run = site
    assert run() == 0
    assert capsys.readouterr().out.splitlines() == ["pages: 1", "drawings: 1 drawn, 0 fell back"]


@SHAPED
@pytest.mark.parametrize("says", ["child_died", "too_slow", "one_tone"])
def test_a_composed_build_says_which_reasons_the_drawings_fell_back_for(says, site, monkeypatch, capsys):
    _, _, run = site
    monkeypatch.setattr(drawn, "draw_night", lambda *each: drawn.Layout("photograph", says, "night"))
    assert run() == 0
    assert capsys.readouterr().out.splitlines() == ["pages: 1", f"drawings: 0 drawn, 1 fell back ({says}=1)"]


def test_a_build_without_photographs_has_no_drawings_line(site, capsys):
    _, plain, _ = site
    assert plain() == 0
    assert capsys.readouterr().out.splitlines() == ["pages: 1"]
