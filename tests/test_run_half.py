"""The site's half of one edition, drawn again from main's code: run_half.py."""
from functools import lru_cache
import json
import os
from pathlib import Path
import subprocess
import sys
import types

import pytest

from src.site_publish import run_half


class FakeLook:
    """Stands in for edition_look: shaping_available says whether this runner has raqm."""

    def __init__(self, here: bool):
        self.here = here

    def shaping_available(self):
        return self.here


def counted(look, drew_shaped):
    calls = []

    def attempt():
        calls.append(look.shaping_available())
        return look.shaping_available() == drew_shaped
    return attempt, calls


def test_plates_drawn_without_shaping_still_match_on_a_runner_with_it_and_the_styles_are_forgotten_around_it():
    look, forgot = FakeLook(here=True), []
    attempt, calls = counted(look, drew_shaped=False)
    assert run_half.both_ways(look, attempt, lambda: forgot.append(look.shaping_available())) == "off"
    assert calls == [True, False]
    assert forgot == [False, True]               # emptied once shaping is off, and again once it is back
    assert look.shaping_available() is True      # put back for what follows


@pytest.mark.parametrize("here, drew, matched, tries", [(True, True, "on", 1), (False, False, "off", 1), (False, True, None, 1), (True, None, None, 2)])
def test_the_shaping_that_matched_is_said_and_off_is_tried_only_when_it_was_on(here, drew, matched, tries):
    look = FakeLook(here=here)
    attempt, calls = counted(look, drew_shaped=drew)
    assert run_half.both_ways(look, attempt) == matched
    assert len(calls) == tries


def test_the_runner_says_whether_it_shapes_text_in_the_edition_log_s_words(capsys):
    run_half.both_ways(FakeLook(here=False), lambda: True)
    assert "raqm available on this runner: no" in capsys.readouterr().out


def test_caches_of_the_plate_code_are_emptied(monkeypatch):
    fake = types.ModuleType("src.zeitgeist.plate.fake_for_test")

    @lru_cache(maxsize=8)
    def style(word):
        return word.upper()
    fake.style = style
    monkeypatch.setitem(sys.modules, fake.__name__, fake)
    style("a")
    run_half.forget_shaped_styles()
    assert style.cache_info().currsize == 0


def test_the_half_is_made_with_sound_s_tools_from_main_s_own_tree():
    assert run_half.TOOLS == Path.cwd() / "tools/launch"
    assert (run_half.TOOLS / "make_half.py").is_file()


RAW = "https://images.unsplash.com/photo-1?ixid=M3wxfDB8MXxhbGx8fHx8fHx8fHwxNzk3NzU5MTkwfA&ixlib=rb-4.1.0&w=400&fit=max&q=60"


def test_the_photograph_is_fetched_from_the_address_the_edition_fetched_it_from(tmp_path, monkeypatch):
    """imgix renders "crop=entropy,edges" and "crop=entropy%2Cedges" as two images whose pixels differ, so run_half asks for the
    photograph with the edition's own function, byte for byte the address the edition used (20 Dec: 0 of 2 plates otherwise)."""
    from src.zeitgeist import visual_router
    feed(tmp_path)
    monkeypatch.setattr(run_half, "ROOT", tmp_path)
    (tmp_path / "ADDRESS.json").write_text(json.dumps({"date": "2026-12-20", "number": "abc", "src": RAW}))
    asked = []

    class Answer:
        content = b"photograph"

        def raise_for_status(self):
            return self

    monkeypatch.setattr("httpx.get", lambda url, **_: asked.append(url) or Answer())
    photo, _src = run_half.fetch(tmp_path / "ADDRESS.json", "2026-12-20", tmp_path)
    assert asked == [visual_router.edition_crop_url(RAW)] and photo.read_bytes() == b"photograph"


def test_the_edition_s_photograph_address_keeps_its_exact_form():
    """The address imgix caches tonight's photograph under; a change to it changes which image both the edition and run_half get."""
    from src.zeitgeist import visual_router
    assert visual_router.edition_crop_url(RAW) == ("https://images.unsplash.com/photo-1?ixid=M3wxfDB8MXxhbGx8fHx8fHx8fHwxNzk3NzU5MTkwfA"
                                                   "&ixlib=rb-4.1.0&w=2400&h=1600&fit=crop&crop=entropy%2Cedges&q=90&fm=jpg")


@pytest.fixture
def halves(monkeypatch):
    """main() with the drawing, the fetch and make_half replaced; records each make_half command."""
    made = []

    def fake_run(words, cwd=None, env=None):
        made.append([str(w) for w in words])
        assert env["PYTHONDONTWRITEBYTECODE"] == "1"
        return subprocess.CompletedProcess(words, 0)
    monkeypatch.setattr(run_half.subprocess, "run", fake_run)
    monkeypatch.setattr(run_half, "fetch", lambda given, day, out: (out / "photograph.jpg", "https://images.unsplash.com/photo-1?fit=crop"))
    return made


@pytest.mark.parametrize("shaping, code, unshaped", [("on", 0, False), ("off", 0, True), (None, 1, None)])
def test_the_half_is_made_only_once_proven_and_with_the_shaping_that_matched(tmp_path, monkeypatch, halves, capsys, shaping, code, unshaped):
    monkeypatch.setattr(run_half, "same_plates", lambda day, photo: (shaping, "plan a" if shaping else ""))
    assert run_half.main("2026-12-20", tmp_path / "out", tmp_path / "ADDRESS.json") == code
    said = capsys.readouterr().out
    if unshaped is None:
        assert halves == [] and "checksums: both plates equal main's" not in said
    else:
        assert len(halves) == 1 and (halves[0][1:3] == ["-c", run_half.UNSHAPED]) is unshaped
        assert halves[0][halves[0].index("--out") + 1] == str(tmp_path / "out" / "half-2026-12-20.json")
        assert said.strip().splitlines()[-1] == "checksums: both plates equal main's, plan a"


def test_a_half_that_make_half_refuses_never_says_the_plates_are_proven(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(run_half, "fetch", lambda given, day, out: (out / "photograph.jpg", "src"))
    monkeypatch.setattr(run_half, "same_plates", lambda day, photo: ("on", "plan a"))
    monkeypatch.setattr(run_half.subprocess, "run", lambda words, cwd=None, env=None: subprocess.CompletedProcess(words, 2))
    assert run_half.main("2026-12-20", tmp_path / "out", tmp_path / "ADDRESS.json") == 3
    assert "checksums: both plates equal main's" not in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["2026-12-20", "OUT", "--address=x.json", "extra"], ["2026-12-20", "OUT", "--address"], ["2026-12-20"],
                                  ["2026-12-20", "OUT", "--addr", "x.json"]])
def test_wrong_words_are_a_refusal_never_a_rehearsal(argv, capsys):
    with pytest.raises(SystemExit) as stop:
        run_half.words(argv)
    assert stop.value.code == 2 and capsys.readouterr().out.startswith("refused: ")


def test_the_address_given_with_an_equals_sign_is_still_the_address():
    assert run_half.words(["2026-12-20", "OUT", "--address=x.json"]).address == Path("x.json")


def test_make_half_without_shaping_really_sees_shaping_off(tmp_path):
    stub = tmp_path / "stub.py"
    stub.write_text("import sys\nfrom src.zeitgeist.plate import edition_look\nprint(edition_look.shaping_available(), sys.argv[1:])\nraise SystemExit(7)\n")
    done = subprocess.run([sys.executable, "-c", run_half.UNSHAPED, str(stub), "a", "b"], cwd=run_half.ROOT, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert done.returncode == 7 and done.stdout.strip() == "False ['a', 'b']"


@pytest.mark.parametrize("fault", [run_half.Refused("main's manifest is of another edition (2026-12-19), not of 2026-12-20"), OSError("unreadable")])
def test_a_refusal_before_drawing_makes_no_half(tmp_path, monkeypatch, halves, capsys, fault):
    def refuse(day, photo):
        raise fault
    monkeypatch.setattr(run_half, "same_plates", refuse)
    assert run_half.main("2026-12-20", tmp_path / "out", tmp_path / "ADDRESS.json") == 2
    assert halves == [] and capsys.readouterr().out.strip().splitlines()[-1].startswith("refused: ")


def test_an_out_folder_that_is_there_already_is_refused(tmp_path, halves):
    (tmp_path / "out").mkdir()
    assert run_half.main("2026-12-20", tmp_path / "out") == 2 and halves == []


def test_a_rehearsal_makes_its_half_from_main_s_small_photograph(tmp_path, halves):
    assert run_half.main("2026-12-20", tmp_path / "out") == 0
    assert str(run_half.ROOT / "assets/pulse/2026-12-20.webp") in halves[0] and "invented" in halves[0]


def feed(tmp_path, number="abc"):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": "2026-12-20", "image_url": f"https://unsplash.com/photos/{number}"}]}))


@pytest.mark.parametrize("row, why", [({"date": "2026-12-20", "number": "other", "src": "https://images.unsplash.com/photo-1"}, "another photograph"),
                                      ({"date": "2026-12-19", "number": "abc", "src": "https://images.unsplash.com/photo-1"}, "another photograph"),
                                      ({"date": "2026-12-20", "number": "abc", "src": "https://example.test/photo-1"}, "not an address of Unsplash")])
def test_the_address_must_be_main_s_own_photograph_on_unsplash(tmp_path, monkeypatch, row, why):
    feed(tmp_path)
    monkeypatch.setattr(run_half, "ROOT", tmp_path)
    (tmp_path / "ADDRESS.json").write_text(json.dumps(row))
    with pytest.raises(run_half.Refused, match=why):
        run_half.fetch(tmp_path / "ADDRESS.json", "2026-12-20", tmp_path)


def test_main_s_manifest_of_another_edition_is_refused_before_drawing(tmp_path, monkeypatch):
    for folder in ("assets", "data"):
        (tmp_path / folder).mkdir()
    (tmp_path / "assets/pulse_manifest.json").write_text(json.dumps({"date": "2026-12-19", "files": {}, "archetype": "x"}))
    (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": "2026-12-20"}]}))
    monkeypatch.setattr(run_half, "ROOT", tmp_path)
    with pytest.raises(run_half.Refused, match="another edition"):
        run_half.same_plates("2026-12-20", tmp_path / "photo.jpg")


class Plan:
    lettering, voice, gloss_face, setting = "v2", "instrument", "wide", "standard"

    def __str__(self):
        return "plan a"


@pytest.fixture
def edition(tmp_path, monkeypatch):
    """main's manifest, feed and two plates in a tmp checkout; the drawing code faked so each plan draws the bytes given."""
    import hashlib
    from PIL import Image
    import src.zeitgeist.plate as plate_code
    from src.sound import handover
    from src.zeitgeist import visual_router
    published = [b"light plate", b"dark plate"]
    files = {}
    for (path, _), data in zip(handover.PLATES, published):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
        files[path] = hashlib.sha256(data).hexdigest()
    (tmp_path / handover.MANIFEST_PATH).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / handover.MANIFEST_PATH).write_text(json.dumps({"date": "2026-12-20", "archetype": "S1_BLEED", "files": files}))
    (tmp_path / handover.FEED_PATH).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / handover.FEED_PATH).write_text(json.dumps({"entries": [{"date": "2026-12-20"}]}))
    Image.new("RGB", (4, 4)).save(tmp_path / "photograph.jpg")
    drawn = {"pair": list(published)}
    look = types.SimpleNamespace(shaping_available=lambda: False, render_edition_pair=lambda hero, **kw: drawn["pair"])
    monkeypatch.setattr(run_half, "ROOT", tmp_path)
    monkeypatch.setattr(handover, "feed_values", lambda entry: {"word": "w", "phrase": "p", "name": "n"})
    monkeypatch.setattr(plate_code, "edition_look", look, raising=False)
    monkeypatch.setattr(visual_router, "encode_plate", lambda plate: plate)
    monkeypatch.setitem(sys.modules, "make_half", types.SimpleNamespace(plans=lambda *a: [Plan()]))
    return tmp_path, drawn, handover


def test_the_real_comparison_proves_only_plates_equal_to_main_s(edition, capsys):
    root, drawn, _ = edition
    assert run_half.same_plates("2026-12-20", root / "photograph.jpg") == ("off", "v2 instrument wide standard")
    drawn["pair"] = [b"light plate", b"another dark plate"]
    assert run_half.same_plates("2026-12-20", root / "photograph.jpg") == (None, "")
    assert "none of 1 plans gives both plates (most equal: 1 of 2)" in capsys.readouterr().out


def commit(root):
    for words in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "an edition"]):
        subprocess.run(["git", *words], cwd=root, check=True, capture_output=True)


def test_an_older_edition_is_proven_against_the_plates_that_main_had_on_its_night(edition, capsys):
    """A page is made again by daylight, when the next edition is on main."""
    root, drawn, handover = edition
    commit(root)
    for (path, _), data in zip(handover.PLATES, (b"next light", b"next dark")):
        (root / path).write_bytes(data)
    (root / handover.MANIFEST_PATH).write_text(json.dumps({"date": "2026-12-21", "archetype": "S1_PLATE", "files": {}}))
    commit(root)
    assert run_half.same_plates("2026-12-20", root / "photograph.jpg")[0] == "off"
    assert "come from main's history" in capsys.readouterr().out
    drawn["pair"] = [b"next light", b"next dark"]
    assert run_half.same_plates("2026-12-20", root / "photograph.jpg") == (None, "")


def test_an_edition_that_was_drawn_again_is_the_one_that_the_feed_names(edition):
    root, _, handover = edition
    (root / handover.FEED_PATH).write_text(json.dumps({"entries": [{"date": "2026-12-20", "publication_id": "the second"}]}))
    commit(root)
    (root / handover.MANIFEST_PATH).write_text(json.dumps({"date": "2026-12-21", "files": {}}))
    commit(root)
    with pytest.raises(run_half.Refused, match="history has none of 2026-12-20"):
        run_half.same_plates("2026-12-20", root / "photograph.jpg")


def test_a_plate_on_main_that_differs_from_main_s_manifest_is_refused(edition):
    root, _, handover = edition
    (root / handover.PLATES[1][0]).write_bytes(b"changed")
    with pytest.raises(run_half.Refused, match="differs from main's manifest"):
        run_half.same_plates("2026-12-20", root / "photograph.jpg")


def test_a_plate_that_the_edition_stored_smaller_gives_the_same_half(tmp_path, monkeypatch):
    """A photograph too fine for the plate's budget is stored smaller than it was drawn. Its half is the one of the full plate. Another
    photograph is refused at every width, and so is a width that the edition never stores."""
    from itertools import islice
    import make_half
    from PIL import Image, ImageDraw
    from src.sound import handover
    from src.zeitgeist import visual_router
    from src.zeitgeist.plate import edition_look as look
    wall = Image.new("RGB", (1200, 800), (150, 70, 50))
    draw = ImageDraw.Draw(wall)
    for row in range(0, 800, 10):
        draw.line((0, row, 1200, row), (205, 180, 160), 2)
        for brick in range(row % 20, 1200, 20):
            draw.line((brick, row, brick, row + 10), (205, 180, 160), 2)
    wall.save(tmp_path / "wall.png")
    wall.rotate(180).point(lambda tone: 255 - tone).save(tmp_path / "other.png")
    day, word, phrase = "2030-02-03", "BRICKWORK", "A wall of small stones in the light."
    credit = "Photograph by A Sample Name"
    few = list(islice(make_half.plans(look, "S1_BLEED", day, wall, word, phrase, credit), 3))
    light = look.render_edition_pair(wall, word=word, gloss=phrase, date_iso=day, credit=credit, plan=few[2])[0]   # 2074 high: at 1800 across its height is rounded
    monkeypatch.setattr(make_half, "plans", lambda *_: iter(few))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    entry = {"date": day, "publication_id": "a sample", "artwork_title": word, "gloss": phrase, "unsplash_photographer": "A Sample Name",
             "unsplash_profile_url": "https://unsplash.com/@sample", "artwork_url": "https://unsplash.com/photos/sample"}
    halves = {}
    for across in (light.width, *visual_router.PLATE_FALLBACK_WIDTHS, 1500):
        main = tmp_path / f"main-{across}"
        plate = light.resize((across, round(light.height * across / light.width)), Image.Resampling.LANCZOS)
        for path, data in ((handover.PLATES[0][0], visual_router.encode_plate(plate)), ("src/none", b""), ("assets/fonts/none", b""), (handover.FEED_PATH, json.dumps({"entries": [entry]}).encode()),
                           (handover.MANIFEST_PATH, json.dumps({"date": day, "publication_id": "a sample", "archetype": "S1_BLEED"}).encode())):
            (main / path).parent.mkdir(parents=True, exist_ok=True)
            (main / path).write_bytes(data)
        commit(main)
        asked = lambda photo: types.SimpleNamespace(date=day, photo=tmp_path / photo, addresses=None, src="invented", out=main / f"{photo}.json", branch="HEAD", main="HEAD", repo=main)
        if across == 1500:   # no width of the edition's
            with pytest.raises(make_half.Refused, match="no plate of its size"):
                make_half.make(asked("wall.png"))
            continue
        make_half.make(asked("wall.png"))
        halves[across] = json.loads((main / "wall.png.json").read_text("utf-8"))
        with pytest.raises(make_half.Refused, match="none of 3 plans"):
            make_half.make(asked("other.png"))
    assert list(halves) == [2400, 1800, 1200]
    assert halves[1800] == halves[1200] == halves[2400]
