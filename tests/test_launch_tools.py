"""Tests of the launch tools. Invented data only; a guard stops every connection that is not to this Mac."""
import functools
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import urllib.error

import numpy as np
from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "tools" / "launch"
for each in (str(HERE), str(ROOT)):
    if each not in sys.path:
        sys.path.insert(0, each)
REPO = Path(os.environ.get("LAUNCH_REPO", str(ROOT)))
COMMIT = os.environ.get("LAUNCH_COMMIT", "HEAD")
DAY = "2030-02-03"
END = chr(36)  # the end of a line in an Apache pattern; the repository's tests keep that character out of their text
JAMENDO = "https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32"
WORDS_DIR = Path(tempfile.mkdtemp(prefix="launch-words-"))
WORDS = WORDS_DIR / "words.txt"
WORDS.write_text("# invented words for the tests\nlanternwick\nmoth-ledger\n")
PLAIN = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PRIVATE_WORDS_FILE": str(WORDS)}
for _name in ("JAMENDO_CLIENT_ID", "SITE_HIDDEN_PATH", "APACHE_BIN", "APACHE_MODULES"):
    PLAIN.pop(_name, None)


STATUS = re.compile(r"\[(make_first|make_half|check_live|visitors|local_server)\] (ok|refused=\d+(?: code=[a-z0-9_-]{1,40})?|failed=\d+ error=\w+)")


def tool_run(*args, **kwargs):
    """subprocess.run; the status line that each tool ends with is taken off stdout (the tests for it use tool_run.raw)."""
    done = subprocess.run(*args, **kwargs)
    if tool_run.strip and isinstance(done.stdout, str):
        lines = done.stdout.splitlines()
        if lines and STATUS.fullmatch(lines[-1]):
            done.stdout = "\n".join(lines[:-1]) + ("\n" if len(lines) > 1 else "")
    return done


tool_run.strip = True


def raqm_ready() -> bool:
    try:
        from src.sound import drawn
    except ImportError:
        return False
    return drawn.can_shape()


def require_raqm() -> None:
    if not raqm_ready():
        pytest.skip("libraqm is not installed: the letters cannot be drawn")


def apache_paths() -> tuple[str, str]:
    """The binary and the module folder as a person would name them, apart from the tool's own code."""
    if os.environ.get("APACHE_BIN"):
        return os.environ["APACHE_BIN"], os.environ.get("APACHE_MODULES", "")
    if sys.platform == "darwin":
        return "/usr/sbin/httpd", os.environ.get("APACHE_MODULES", "/usr/libexec/apache2")
    return "/usr/sbin/apache2", os.environ.get("APACHE_MODULES", "/usr/lib/apache2/modules")


def apache_class():
    binary, modules = apache_paths()
    if not (os.access(binary, os.X_OK) and Path(modules).is_dir()):
        pytest.skip("no Apache here: " + binary)
    from local_server import Apache
    return Apache


@pytest.fixture(autouse=True)
def only_this_mac(monkeypatch):
    real = socket.socket.connect

    def connect(self, address):
        assert not isinstance(address, tuple) or address[0] == "127.0.0.1", f"a connection to {address[0]}"
        return real(self, address)
    monkeypatch.setattr(socket.socket, "connect", connect)


def git(root, *words):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *words], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="session")
def world(tmp_path_factory):
    """A repository with the real builder and one invented past night, and the invented facts beside it."""
    root = tmp_path_factory.mktemp("repo")
    packed = tool_run(["git", "archive", COMMIT, "src", "tests/listen_records.py"], cwd=REPO, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        tar.extractall(root, filter="data")
    script = "import json;from tests import listen_records as r;n=r.night('S1_PLATE','%s');print(json.dumps([n,r.feed_entry(n),r.half_of('S1_PLATE')]))" % DAY
    night, entry, half = json.loads(tool_run([sys.executable, "-c", script], cwd=root, env=PLAIN, check=True, capture_output=True, text=True).stdout)
    plates = {}
    for name, shade in (("light", 200), ("dark", 40)):
        buffer = io.BytesIO()
        Image.new("RGB", (1200, 1004), (shade, shade, shade)).save(buffer, "WEBP", quality=60)
        plates[name] = buffer.getvalue()
    later = {**entry, "date": "2030-02-04", "publication_id": "f" * 20}
    (root / "data").mkdir()
    (root / "assets").mkdir()
    (root / "data/pulse_feed.json").write_text(json.dumps({"entries": [later, entry]}))
    for name, raw in plates.items():
        (root / f"assets/daily_pulse_{name}.webp").write_bytes(raw)
    manifest = {"date": DAY, "publication_id": entry["publication_id"],
                "files": {f"assets/daily_pulse_{name}.webp": hashlib.sha256(raw).hexdigest() for name, raw in plates.items()}}
    (root / "assets/pulse_manifest.json").write_text(json.dumps(manifest))
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "the night")
    # The next night takes the place of the plates, as on the real main.
    (root / "assets/daily_pulse_light.webp").write_bytes(plates["dark"])
    (root / "assets/pulse_manifest.json").write_text(json.dumps({**manifest, "date": "2030-02-04", "publication_id": "f" * 20}))
    git(root, "commit", "-qam", "the next night")
    return {"root": root, "night": night, "plates": {name: hashlib.sha256(raw).hexdigest() for name, raw in plates.items()}, "half": {"kind": "listen_half", "date": DAY, "publication_id": entry["publication_id"], "half": half}}


ROW = {"date": DAY, "reason": "chosen", "title": "The Door Left Open", "track_id": "1000001", "maker_id": "77", "invented": None,
       "unsaid": "Somebody is still awake and hopes for a knock.", "pick_why": "It speaks to the third post of the day.", "titles_named": ["The Door Left Open"]}


def facts_of(night):
    shape = [round(value * 100) for value in night["recording"]["shape"]]
    return {"piece": night["piece"], "recording": {"schema_version": 1, "date": DAY, "url": night["piece"]["url"], "stream_url": JAMENDO, "seconds": 223, "loudness": shape}}


def build(world, folder, row=ROW, facts=None, half=None, out=None, extra=(), env=None, raqm=True):
    """One run of make_first.py build with the given changes; its answer and the out folder."""
    if raqm:
        require_raqm()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "trial.json").write_text(json.dumps(row if isinstance(row, list) else [{"date": "2030-01-01", "reason": "none_fits"}, row]))
    (folder / "facts.json").write_text(json.dumps(facts or facts_of(world["night"])))
    (folder / "half.json").write_text(json.dumps(half or world["half"]))
    out = out or folder / "out"
    done = tool_run([sys.executable, str(HERE / "make_first.py"), "build", DAY, "--repo", str(world["root"]), "--branch", "main", "--main", "main",
                           "--track", str(folder / "trial.json"), "--facts", str(folder / "facts.json"), "--half", str(folder / "half.json"),
                           "--out", str(out), *extra], env=env or PLAIN, capture_output=True, text=True)
    return done, out


@pytest.fixture(scope="session")
def made(world, tmp_path_factory):
    done, out = build(world, tmp_path_factory.mktemp("made"))
    assert done.returncode == 0, done.stdout + done.stderr
    return out


def text_of(folder):
    return "\n".join(path.read_text("utf-8") for path in sorted(folder.rglob("*")) if path.is_file() and (path.suffix in {".html", ".css", ".txt"} or path.name == ".htaccess") and path.parent.name not in {"a", "fonts"})


def seals(out):
    return json.loads((out / "SEALS.json").read_text())


# make_first.py


def test_four_folders_and_the_same_again(world, made, tmp_path):
    assert {path.name for path in made.iterdir()} == {"PAGE", "QUIET", "HIDDEN", "HIDDEN-QUIET", "SEALS.json"}
    facts = seals(made)
    assert facts["commit"] == git(world["root"], "rev-parse", "main") and facts["date"] == DAY
    done, again = build(world, tmp_path)
    assert done.returncode == 0
    other = seals(again)
    assert [other["seals"][name] for name in ("PAGE", "QUIET")] == [facts["seals"][name] for name in ("PAGE", "QUIET")]
    assert other["hidden"] != facts["hidden"]


def build_quiet(world, folder, extra=()):
    """make_first.py build for a night without music: no trial, no facts."""
    require_raqm()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "half.json").write_text(json.dumps(world["half"]))
    return tool_run([sys.executable, str(HERE / "make_first.py"), "build", DAY, "--repo", str(world["root"]), "--branch", "main", "--main", "main",
                           "--no-music", "--half", str(folder / "half.json"), "--out", str(folder / "out"), *extra], env=PLAIN, capture_output=True, text=True), folder / "out"


def test_a_night_without_music_gives_quiet_and_hidden_quiet_and_asks_nobody(world, tmp_path):
    done, out = build_quiet(world, tmp_path / "quiet")
    assert done.returncode == 0, done.stdout + done.stderr
    assert sorted(path.name for path in out.iterdir()) == ["HIDDEN-QUIET", "QUIET", "SEALS.json"]
    facts = seals(out)
    assert facts["music"] is None and sorted(facts["seals"]) == ["HIDDEN-QUIET", "QUIET"] and set(facts["pictures"]) == {"QUIET"}
    for name, seal in facts["seals"].items():
        assert verify(out, name, seal).returncode == 0
    assert "<audio" not in text_of(out / "QUIET") and "jamendo" not in text_of(out / "QUIET").casefold()
    # Without music no outside terms ask for the privacy link, so its absence is no reason to stop.
    assert "privacy" not in done.stdout, done.stdout


def test_a_night_without_music_takes_no_trial_and_a_night_with_music_needs_one(world, tmp_path):
    (tmp_path / "t.json").write_text("[]")
    done, _ = build_quiet(world, tmp_path / "both", ("--track", str(tmp_path / "t.json")))
    assert done.returncode != 0 and "--no-music" in done.stdout + done.stderr
    half = tmp_path / "half.json"
    half.write_text(json.dumps(world["half"]))
    done = tool_run([sys.executable, str(HERE / "make_first.py"), "build", DAY, "--repo", str(world["root"]), "--branch", "main", "--main", "main",
                           "--half", str(half), "--out", str(tmp_path / "none")], env=PLAIN, capture_output=True, text=True)
    assert done.returncode != 0 and "--track" in done.stdout + done.stderr


# What the cloud runner keeps of the two lines: nothing else is read.
COMPOSED = re.compile(r"composed: (PAGE|QUIET) (drawn: (?:in the sky|left free|inside|under)|space: (?:across|aside|corner|edge|facing|light|room|spine|whole|window))(?: \(([a-z0-9 ,:_-]{0,80})\))?")
FELL_BACK = re.compile(r"fallback: (PAGE|QUIET) drawing fell back to photograph, reason: ([a-z0-9_-]{1,40})")


def a_photograph(path, flat=False):
    """A photograph file: hills made of numbers, or one flat grey that no drawing can be made of."""
    import make_first
    if flat:
        Image.new("RGB", (1200, 800), (128, 128, 128)).save(path, "WEBP")
    else:
        path.write_bytes(make_first.generated_picture())
    return path


def lines_of(done, pattern):
    """The lines of the build's answer that fit the pattern, by the name of the folder they speak of."""
    return {found[1]: found for found in map(pattern.fullmatch, done.stdout.splitlines()) if found}


def test_compose_builds_a_page_and_says_what_it_chose(world, tmp_path):
    photo = a_photograph(tmp_path / "photo.webp")
    done, out = build(world, tmp_path / "b", extra=("--compose", str(photo)))
    assert done.returncode == 0, done.stdout + done.stderr[-600:]
    chosen = lines_of(done, COMPOSED)
    assert set(chosen) == {"PAGE", "QUIET"} and not lines_of(done, FELL_BACK) and "gives no drawing" not in done.stdout
    # both pages take the drawing that puts the word in the picture, for this photograph too
    assert chosen["QUIET"][2].startswith("drawn: ") and chosen["PAGE"][2].startswith("drawn: "), done.stdout
    assert seals(out)["picture"]["template"] != "photograph"
    assert (out / "PAGE" / DAY / "index.html").is_file() and (out / "QUIET" / DAY / "index.html").is_file()


def a_night_photograph(path):
    """A dark wall with one lamp: mostly dark, as the page in the photograph's light asks."""
    y, x = np.mgrid[0:800, 0:1200]
    lamp = np.exp(-((x - 800) ** 2 + (y - 250) ** 2) / 9000)[..., None]
    Image.fromarray((np.array([22, 18, 30]) + lamp * [220, 170, 90]).clip(0, 255).astype("uint8")).save(path, "WEBP", quality=92)
    return path


def test_a_named_page_is_built_and_its_files_are_ones_that_may_go_up(world, tmp_path):
    photo = a_night_photograph(tmp_path / "photo.webp")
    done, out = build_quiet(world, tmp_path / "light", ["--compose", str(photo), "--pick", "space: light"])
    assert done.returncode == 0, done.stdout + done.stderr[-600:]
    assert lines_of(done, COMPOSED)["QUIET"][2] == "space: light" and seals(out)["picture"]["space"] == "light"
    assert [path.name[:5] for path in (out / "QUIET" / DAY).glob("*.webp")].count("cast.") == 1
    assert verify(out, "QUIET", seals(out)["seals"]["QUIET"]).returncode == 0
    done, out = build_quiet(world, tmp_path / "drawn", ["--compose", str(a_photograph(tmp_path / "hills.webp")), "--pick", "drawn: under"])
    assert lines_of(done, COMPOSED)["QUIET"][2] == "drawn: under", done.stdout


def test_a_scene_is_built_in_the_dress_of_its_choice_file(world, tmp_path):
    choice = tmp_path / "choice.json"
    choice.write_text(json.dumps({"pick": "space: corner", "focus": [0.7, 0.2], "home": [0.4, 0.6], "keep": [], "tones": [0, 0.1, 0.3], "dress": {
        "bg": "#101112", "ink": "#eeeeee", "quiet": "#a0a0a0", "accent": "#ffe2a0", "word": "#e9dcc0", "font": "instr"}}))
    photo = str(a_night_photograph(tmp_path / "photo.webp"))
    done, out = build_quiet(world, tmp_path / "scene", ["--compose", photo, "--pick", "space: corner", "--photo-facts", str(choice)])
    assert lines_of(done, COMPOSED)["QUIET"][2] == "space: corner", done.stdout
    style = "".join(path.read_text("utf-8") for path in (out / "QUIET" / DAY).glob("night*.css"))
    assert "--bg:#101112" in style and "--hx:40%" in style


def test_a_page_with_an_icon_of_its_own_may_go_up(world, tmp_path):
    (choice := tmp_path / "choice.json").write_text(json.dumps({"pick": "space: whole", "icon": {"finish": "color", "of": [0.6, 0.2, 0.74, 0.42]}}))
    photo = str(a_night_photograph(tmp_path / "photo.webp"))
    done, out = build(world, tmp_path / "icon", extra=("--compose", photo, "--pick", "space: whole", "--photo-facts", str(choice)))
    assert done.returncode == 0 and {"icon: PAGE color", "icon: QUIET color"} <= set(done.stdout.splitlines()), done.stdout + done.stderr[-600:]
    for name, squares in (("PAGE", 1), ("QUIET", 0)):
        assert len(list((out / name / DAY).glob("tab-*.png"))) == 3 and len(list((out / name / DAY).glob("art-512.*.webp"))) == squares
        assert verify(out, name, seals(out)["seals"][name]).returncode == 0


@pytest.mark.parametrize("name, photograph, marks", [("GAUDETE", a_photograph, ['data-picture="photograph"', 'data-wide="', "engraving."]), ("SOTTO_VOCE", a_night_photograph, ['data-frame="small"', 'data-moves="light"', 'data-bar="loudness"'])])
def test_a_page_that_the_nights_file_holds_is_built_and_may_go_up(world, tmp_path, name, photograph, marks):
    from tests import test_composition
    page = getattr(test_composition, name)
    if name == "GAUDETE":   # this photograph is pale, so its lines need a light ground and a dark ink
        page = {**page, "colours": {part: {"is": shade, "of": "the hills"} for part, shade in (("ground", "#ece4e0"), ("ink", "#241614"), ("accent", "#8a3c34"), ("word", "#ece4e0"))}}
    (choice := tmp_path / "choice.json").write_text(json.dumps({"pick": "composed", "page": page}))
    done, out = build(world, tmp_path / "page", extra=("--compose", str(photograph(tmp_path / "photo.webp")), "--pick", "composed", "--photo-facts", str(choice)))
    assert done.returncode == 0, done.stdout + done.stderr[-600:]
    for folder in ("PAGE", "QUIET"):
        assert {f"composed: {folder} composed", f"icon: {folder} color"} <= set(done.stdout.splitlines()), done.stdout
        page = (out / folder / DAY / "index.html").read_text("utf-8")
        assert 'data-layout="composed"' in page and "tab-64." in page and ('data-bar="' in page) == (folder == "PAGE")
        assert seals(out)["pictures"][folder]["space"] == "composed" and verify(out, folder, seals(out)["seals"][folder]).returncode == 0
    assert all(mark in (out / "PAGE" / DAY / "index.html").read_text("utf-8") for mark in marks)


def test_a_page_in_the_shade_is_built_and_its_mask_may_go_up(world, tmp_path):
    from tests.test_shade import a_room, in_the_shade
    Image.open(io.BytesIO(a_room())).save(tmp_path / "photo.webp", "WEBP", quality=92)
    (choice := tmp_path / "choice.json").write_text(json.dumps({"pick": "composed", "repeat": True, "page": in_the_shade()}))
    done, out = build(world, tmp_path / "page", extra=("--compose", str(tmp_path / "photo.webp"), "--pick", "composed", "--photo-facts", str(choice)))
    assert done.returncode == 0, done.stdout + done.stderr[-600:]
    for folder, there in (("PAGE", True), ("QUIET", False)):   # without a piece nothing would open it
        assert verify(out, folder, seals(out)["seals"][folder]).returncode == 0 and list((out / folder / DAY).glob("shade.*.webp"))
        assert ('class="shade"' in (out / folder / DAY / "index.html").read_text("utf-8")) == there


def test_a_touch_that_still_waits_is_refused_also_in_a_file_that_somebody_wrote(world, tmp_path):
    from tests.test_composition import SOTTO_VOCE
    page = {**SOTTO_VOCE, "touch": {"kind": "linger", "on": "the flame", "at": None, "says": "a hand keeps the flame"}}
    (choice := tmp_path / "choice.json").write_text(json.dumps({"pick": "composed", "page": page}))
    done, out = build_quiet(world, tmp_path / "q", ["--compose", str(a_night_photograph(tmp_path / "photo.webp")), "--pick", "composed", "--photo-facts", str(choice)])
    assert done.returncode == 2 and "the touch linger waits" in done.stdout and not out.exists(), done.stdout + done.stderr[-600:]


@pytest.mark.parametrize("page, code", [({"page": {}}, "page_file"), ({}, "page_file"), (None, "other")])
def test_a_page_that_the_nights_file_does_not_hold_is_refused(world, tmp_path, page, code):
    (choice := tmp_path / "choice.json").write_text(json.dumps(page))
    done, out = build_quiet(world, tmp_path / "q", ["--compose", str(a_night_photograph(tmp_path / "photo.webp")), "--pick", "composed", *([] if page is None else ["--photo-facts", str(choice)])])
    assert done.returncode == 2 and done.stdout.startswith(f"refused: {code} ") and not out.exists(), done.stdout


@pytest.mark.parametrize("words, code", [(["--compose", "PHOTO", "--pick", "space: window"], "not_possible"), (["--pick", "space: light"], "other")])
def test_a_page_that_the_night_does_not_allow_is_refused(world, tmp_path, words, code):
    photo = str(a_night_photograph(tmp_path / "photo.webp"))
    done, out = build_quiet(world, tmp_path / "q", [photo if word == "PHOTO" else word for word in words])
    assert done.returncode == 2 and done.stdout.startswith(f"refused: {code} ") and not out.exists(), done.stdout


def test_after_a_page_like_its_own_the_night_takes_another_arrangement(world, tmp_path):
    photo = str(a_photograph(tmp_path / "photo.webp"))   # by the usual rule this night has its word inside the drawing
    done, _ = build_quiet(world, tmp_path / "other", ["--compose", photo, "--unlike", "in the drawing, inside"])
    assert lines_of(done, COMPOSED)["QUIET"][2] == "drawn: under", done.stdout


@pytest.mark.parametrize("words", [["--unlike", "under, centre"], ["--compose", "PHOTO", "--pick", "space: whole", "--unlike", "under, centre"]])
def test_the_place_of_the_last_page_needs_the_rule(world, tmp_path, words):
    photo = str(a_night_photograph(tmp_path / "photo.webp"))
    done, out = build_quiet(world, tmp_path / "q", [photo if word == "PHOTO" else word for word in words])
    assert done.returncode == 2 and done.stdout.startswith("refused: other ") and not out.exists(), done.stdout


def test_compose_without_music_reads_the_facts_of_the_photograph(world, tmp_path):
    """Facts reach compose: the same photograph, one that gives no drawing, is shown from edge to edge, or whole, as what must be seen allows."""
    photo = a_photograph(tmp_path / "photo.webp", flat=True)
    kept = {"none": None, "small": [[0.4, 0.4, 0.6, 0.6]], "all": [[0.0, 0.0, 1.0, 1.0]]}
    picked = {}
    for label, keep in kept.items():
        extra = ["--compose", str(photo)]
        if keep:
            (tmp_path / f"{label}.json").write_text(json.dumps({"focus": [0.5, 0.5], "keep": keep, "tones": [0.2, 0.4, 0.6]}))
            extra += ["--photo-facts", str(tmp_path / f"{label}.json")]
        done, out = build_quiet(world, tmp_path / label, extra)
        assert done.returncode == 0, done.stdout + done.stderr[-600:]
        picked[label] = lines_of(done, COMPOSED)["QUIET"][2]
        assert set(lines_of(done, COMPOSED)) == {"QUIET"} and seals(out)["picture"]["space"] == picked[label].removeprefix("space: ")
    assert picked == {"none": "space: whole", "small": "space: edge", "all": "space: whole"}
    (tmp_path / "bad.json").write_text(json.dumps({"focus": [2, 2], "keep": [], "tones": [0.2, 0.4, 0.6]}))
    done, out = build_quiet(world, tmp_path / "bad", ["--compose", str(photo), "--photo-facts", str(tmp_path / "bad.json")])
    assert done.returncode == 2 and done.stdout.startswith("refused: ") and not out.exists(), done.stdout


@pytest.mark.parametrize("other", ["--photograph", "--drawings", "--layout"])
def test_compose_is_refused_with_another_way_to_choose_the_page(world, tmp_path, other):
    photo = a_photograph(tmp_path / "photo.webp")
    value = {"--photograph": str(photo), "--drawings": str(tmp_path), "--layout": "edge"}[other]
    done, out = build(world, tmp_path / "b", extra=("--compose", str(photo), other, value))
    assert done.returncode == 2 and done.stdout.startswith("refused: ") and "--compose" in done.stdout and other in done.stdout and not out.exists(), done.stdout


def test_a_photograph_that_gives_no_drawing_gives_the_photograph_page(world, tmp_path):
    flat = a_photograph(tmp_path / "flat.webp", flat=True)
    done, out = build(world, tmp_path / "b", extra=("--photograph", str(flat)))
    assert done.returncode == 0 and "refused" not in done.stdout, done.stdout + done.stderr[-600:]
    fell = lines_of(done, FELL_BACK)
    assert set(fell) == {"PAGE", "QUIET"} and fell["PAGE"][2] == fell["QUIET"][2] and fell["PAGE"][2], done.stdout
    assert not lines_of(done, COMPOSED) and seals(out)["picture"]["template"] == "photograph"
    for name, seal in seals(out)["seals"].items():
        assert verify(out, name, seal).returncode == 0
    # a night without music has one page and says so once
    done, out = build_quiet(world, tmp_path / "q", ["--photograph", str(flat)])
    assert done.returncode == 0 and set(lines_of(done, FELL_BACK)) == {"QUIET"}, done.stdout


def test_compose_without_music_takes_a_drawing_when_one_is_made(world, tmp_path):
    photo = a_photograph(tmp_path / "photo.webp")
    done, out = build_quiet(world, tmp_path / "q", ["--compose", str(photo)])
    assert done.returncode == 0, done.stdout + done.stderr[-600:]
    chosen = lines_of(done, COMPOSED)
    assert set(chosen) == {"QUIET"} and chosen["QUIET"][2].startswith("drawn: "), done.stdout
    assert seals(out)["picture"]["template"] != "photograph"


def test_compose_of_a_photograph_that_gives_no_drawing_takes_a_space(world, tmp_path):
    flat = a_photograph(tmp_path / "flat.webp", flat=True)
    done, out = build(world, tmp_path / "b", extra=("--compose", str(flat)))
    assert done.returncode == 0 and "refused" not in done.stdout, done.stdout + done.stderr[-600:]
    chosen = lines_of(done, COMPOSED)
    assert set(chosen) == {"PAGE", "QUIET"} and all(each[2].startswith("space: ") for each in chosen.values())
    assert seals(out)["picture"]["template"] == "photograph"


def a_choice(pick, reason, fixed="the fixed rule with music: "):
    """What compose.record_of gives for a night: every candidate with its own reason, the pick, and the reason of the rule."""
    return {"candidates": [{"name": pick, "files": None, "reason": reason}], "pick": pick, "reason": fixed + reason}


def test_the_two_lines_say_what_compose_chose_and_why_a_drawing_gave_way():
    import make_first
    choice = a_choice("drawn: in the sky", "a place in the sky")
    assert make_first.page_notes("PAGE", {"composed": choice}, {"fallback": "damaged"}) == [
        "composed: PAGE drawn: in the sky (a place in the sky)", "fallback: PAGE drawing fell back to photograph, reason: damaged"]
    assert make_first.page_notes("QUIET", {"composed": choice}, {"template": "photograph"}) == ["composed: QUIET drawn: in the sky (a place in the sky)"]
    assert make_first.page_notes("QUIET", {}, {}) == []
    assert make_first.page_notes("QUIET", {"composed": a_choice("space: edge", "")}, {}) == ["composed: QUIET space: edge"]
    assert make_first.page_notes("QUIET", {}, {"fallback": "!!"}) == ["fallback: QUIET drawing fell back to photograph, reason: unknown"]


def test_the_two_lines_are_in_lower_case():
    import make_first
    assert make_first.page_notes("PAGE", {"composed": a_choice("space: edge", "The Whole Photograph, Nothing LOST")}, {"fallback": "Almost No Colour"}) == [
        "composed: PAGE space: edge (the whole photograph, nothing lost)", "fallback: PAGE drawing fell back to photograph, reason: almost_no_colour"]


def every_reason():
    """Every reason that compose, the drawing and the page's plan can give, taken from the code itself, and the names of the faults that draw_night passes on."""
    import ast
    import inspect
    from src.sound import compose, drawn, engrave, listen_page
    found = set(compose.SPACE_REASONS.values()) | set(engrave.REASONS) | set(compose.PICTURE_SAYS_NO) | {"OSError", "ValueError", "KeyError", "RecursionError", "UnicodeDecodeError"}
    for source in (inspect.getsource(drawn), inspect.getsource(compose), *map(inspect.getsource, (listen_page._seal_reason, listen_page._layout_reason, listen_page.plan_picture))):
        found |= {each.value for each in ast.walk(ast.parse(source.lstrip())) if isinstance(each, ast.Constant) and isinstance(each.value, str) and 2 < len(each.value) < 200 and "\n" not in each.value}
    return sorted(found)


def test_every_reason_that_the_code_can_give_makes_a_line_that_the_runner_reads():
    import make_first
    reasons = every_reason()
    assert {"almost no colour in it", "other night", "too long", "OSError", "colour_too_flat", "empty place for short word"} <= set(reasons) and len(reasons) > 40
    from src.sound import compose
    assert any(len(f"the fixed rule with music: {each}") > 80 for each in compose.SPACE_REASONS.values())
    for reason in reasons:
        for pick in ("drawn: in the sky", "drawn: left free", "drawn: inside", "drawn: under", "space: edge", "space: whole", "space: window"):
            lines = make_first.page_notes("PAGE", {"composed": a_choice(pick, reason)}, {"fallback": reason})
            assert COMPOSED.fullmatch(lines[0]) and FELL_BACK.fullmatch(lines[1]), (reason, lines)
            assert COMPOSED.fullmatch(lines[0])[2] == pick


def test_a_space_says_its_own_reason_and_not_the_rule_before_it(world, tmp_path):
    from src.sound import compose
    photo = a_photograph(tmp_path / "photo.webp", flat=True)
    done, _ = build_quiet(world, tmp_path / "q", ["--compose", str(photo)])
    assert done.returncode == 0, done.stdout
    assert COMPOSED.fullmatch(lines_of(done, COMPOSED)["QUIET"][0]) and compose.SPACE_REASONS["whole"] in done.stdout and "fixed rule" not in done.stdout


def world_night():
    """The invented night's public record, as listen_records makes it."""
    script = "import json;from tests import listen_records as r;print(json.dumps(r.night('S1_PLATE','%s')))" % DAY
    return json.loads(tool_run([sys.executable, "-c", script], cwd=ROOT, env=PLAIN, check=True, capture_output=True, text=True).stdout)


def stopped_build(world, folder, reason):
    """make_first.py build --photograph, run through folders.run_tool, with a drawing that gives the layout photograph for this reason."""
    require_raqm()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "trial.json").write_text(json.dumps([ROW]))
    (folder / "facts.json").write_text(json.dumps(facts_of(world["night"])))
    (folder / "half.json").write_text(json.dumps(world["half"]))
    photo = a_photograph(folder / "photo.webp")
    script = f"""import sys
sys.path[:0] = [{str(HERE)!r}, {str(ROOT)!r}]
from src.sound import drawn
drawn.draw_night = lambda *words: drawn.Layout("photograph", {reason!r})
import folders, make_first
raise SystemExit(folders.run_tool("make_first", make_first.main))"""
    words = ["build", DAY, "--repo", str(world["root"]), "--branch", "main", "--main", "main", "--track", str(folder / "trial.json"), "--facts", str(folder / "facts.json"),
             "--half", str(folder / "half.json"), "--out", str(folder / "out"), "--photograph", str(photo)]
    return subprocess.run([sys.executable, "-c", script, *words], capture_output=True, text=True, env=PLAIN)


@pytest.mark.parametrize("reason, code", [("damaged", "damaged"), ("not_a_picture", "not_a_picture"), ("OSError", "oserror")])
def test_a_stop_ends_with_its_code_and_its_reason(world, tmp_path, reason, code):
    done = stopped_build(world, tmp_path / "b", reason)
    lines = done.stdout.splitlines()
    assert done.returncode == 2 and not (tmp_path / "b" / "out").exists(), done.stdout + done.stderr[-500:]
    assert lines[-2:] == [f"refused: {code} the drawing failed ({reason}): the build stops and the photograph page is not taken in its place", f"[make_first] refused=2 code={code}"]


def test_a_refusal_has_a_code_in_one_shape_and_compose_keeps_its_own(monkeypatch, tmp_path):
    import folders
    import make_first
    from src.sound import compose
    assert folders.Refused("x").code == "other" and folders.Refused("x", "Bad Code!").code == "bad_code" and len(folders.Refused("x", "a" * 99).code) == 40

    class Stop(ValueError):
        code = "too_big"
    monkeypatch.setattr(compose, "compose_nights", lambda *words: (_ for _ in ()).throw(Stop("the photograph is too big")))
    from src.sound import drawn
    monkeypatch.setattr(drawn, "can_shape", lambda: True)
    with pytest.raises(folders.Refused) as stop:
        make_first.composed_options({"date": DAY}, tmp_path, tmp_path, None, tmp_path)
    assert stop.value.code == "too_big" and "too big" in str(stop.value)


@pytest.mark.parametrize("reason", ["OSError", "KeyError", "not_a_picture", "damaged"])
def test_a_broken_photograph_or_a_fault_of_the_build_is_a_refusal(monkeypatch, tmp_path, reason):
    """draw_night turns every exception into the layout photograph; a broken photograph or a fault of the build stops."""
    import make_first
    from src.sound import drawn, handover
    monkeypatch.setattr(drawn, "can_shape", lambda: True)
    monkeypatch.setattr(handover, "check_record", lambda record: record)
    monkeypatch.setattr(drawn, "draw_night", lambda *words: drawn.Layout("photograph", reason))
    with pytest.raises(make_first.Refused) as stop:
        make_first.draw(b"photograph", {}, tmp_path / "folder")
    assert reason in str(stop.value)


@pytest.mark.parametrize("reason", ["one_tone", "noise", "no_strokes", "ink_too_light", "ink_too_dark", "colour_too_flat", "drawing_too_big", "too_small", "almost no colour in it",
                                    "too_slow", "too_much_memory", "child_died", "too_large", "file_too_big"])
def test_what_the_picture_says_against_a_drawing_and_a_slow_or_failed_drawing_are_a_fall_back(monkeypatch, tmp_path, reason):
    """A slow or failed drawing never stops the build: the night gets the photograph page."""
    import make_first
    from src.sound import drawn, handover
    monkeypatch.setattr(drawn, "can_shape", lambda: True)
    monkeypatch.setattr(handover, "check_record", lambda record: record)
    monkeypatch.setattr(drawn, "draw_night", lambda *words: drawn.Layout("photograph", reason))
    assert make_first.draw(b"photograph", {}, tmp_path / "folder") == reason


@pytest.mark.parametrize("reason", ["too_slow", "too_much_memory", "child_died", "too_large", "file_too_big"])
def test_a_slow_or_failed_drawing_does_not_stop_compose(monkeypatch, tmp_path, reason):
    """Under the build's own block compose takes these reasons as a fall back to a space, whether or not compose itself stops on them."""
    import make_first
    from src.sound import compose, drawn, listen_page
    monkeypatch.setattr(drawn, "can_shape", lambda: True)
    monkeypatch.setattr(drawn, "draw_night", lambda *words: drawn.Layout("photograph", reason))
    night = listen_page.check_record(world_night())
    with make_first.drawing_failures_fall_back():
        found = compose.candidates(night, b"photograph", None, tmp_path / "kept")
    assert found and all(each.name.startswith("space: ") for each in found)


def test_seals_hold_the_picture_of_each_page(made):
    facts = seals(made)
    assert set(facts["pictures"]) == {"PAGE", "QUIET"} and facts["pictures"]["PAGE"] == facts["picture"]
    assert all(set(each) >= {"template", "space", "bytes"} for each in facts["pictures"].values())


def test_layout_takes_its_facts_as_compose_reads_them(world, tmp_path):
    (tmp_path / "good.json").write_text(json.dumps({"focus": [0.5, 0.5], "keep": [[0.4, 0.4, 0.6, 0.6]], "tones": [0.2, 0.4, 0.6]}))
    done, out = build_quiet(world, tmp_path / "good", ["--layout", "edge", "--photo-facts", str(tmp_path / "good.json")])
    assert done.returncode == 0 and seals(out)["pictures"]["QUIET"]["space"] == "edge", done.stdout + done.stderr[-500:]
    for name, text in (("range", json.dumps({"focus": [2, 2], "keep": [], "tones": [0.2, 0.4, 0.6]})), ("key", json.dumps({"focus": [0.5, 0.5]})), ("json", "{")):
        (tmp_path / f"{name}.json").write_text(text)
        done, out = build_quiet(world, tmp_path / name, ["--layout", "edge", "--photo-facts", str(tmp_path / f"{name}.json")])
        assert done.returncode == 2 and done.stdout.startswith("refused: ") and not out.exists(), (name, done.stdout, done.stderr[-300:])


def fake_builder(monkeypatch, reason):
    """A build_site that takes no drawing of the night and says why."""
    from src.sound import listen_page

    def build_site(records, plates, out, without_music=(), templates=None, spaces=None, facts=None):
        return SimpleNamespace(left_out=[], nights=[DAY], pictures={DAY: {"template": "photograph", "space": "whole", "reason": reason, "bytes": 1}})
    monkeypatch.setattr(listen_page, "build_site", build_site)


@pytest.mark.parametrize("reason", ["other lettering", "damaged", "other drawing", "other night", "other version", "cut", "too long", "empty"])
@pytest.mark.parametrize("composed", [False, True])
def test_a_drawing_that_the_builder_rejects_is_a_refusal_also_after_compose(monkeypatch, tmp_path, reason, composed):
    import make_first
    fake_builder(monkeypatch, reason)
    with pytest.raises(make_first.Refused) as stop:
        make_first.build({"date": DAY}, tmp_path, tmp_path / "out", False, {"templates": {DAY: object()}}, composed)
    assert reason in str(stop.value)


def test_a_drawing_that_is_missing_is_a_fall_back_after_compose_and_a_refusal_without_it(monkeypatch, tmp_path):
    import make_first
    fake_builder(monkeypatch, "missing")
    assert make_first.build({"date": DAY}, tmp_path, tmp_path / "out", False, {"templates": {DAY: object()}}, True)["fallback"] == "missing"
    with pytest.raises(make_first.Refused):
        make_first.build({"date": DAY}, tmp_path, tmp_path / "out", False, {"templates": {DAY: object()}}, False)


def test_a_photograph_that_draws_is_drawn_and_says_nothing_of_a_fall_back(world, tmp_path):
    photo = a_photograph(tmp_path / "photo.webp")
    done, out = build(world, tmp_path / "b", extra=("--photograph", str(photo)))
    assert done.returncode == 0, done.stdout + done.stderr[-600:]
    assert not lines_of(done, FELL_BACK) and not lines_of(done, COMPOSED) and seals(out)["picture"]["template"] != "photograph"


def test_page_has_the_music_and_quiet_has_none(made):
    page, quiet = text_of(made / "PAGE"), text_of(made / "QUIET")
    for text in ("The Door Left Open", "Sample Ensemble", "CC BY 3.0", "https://creativecommons.org/licenses/by/3.0/", "https://www.jamendo.com/track/1000001", JAMENDO.replace("&", "&amp;")):
        assert text in page and text not in quiet
    assert "jamendo" not in quiet.lower() and "<audio" not in quiet and "Lantern" in quiet
    assert (made / f"PAGE/{DAY}/index.html").read_bytes() == (made / "PAGE/index.html").read_bytes()
    here, there = ({path.relative_to(made / name).as_posix(): path.read_bytes() for path in (made / name).rglob("*") if path.is_file()} for name in ("PAGE", "QUIET"))
    # The night's style may differ, and with it the mark in its name.
    def plain(names):
        return {re.sub(r"^(.+/night)(?:\.[0-9a-f]{10})?\.css\Z", r"\1.css", name) for name in names}
    assert plain(name for name in here if here[name] != there.get(name)) <= {"index.html", f"{DAY}/index.html", f"{DAY}/night.css", "LICENCES.txt", ".htaccess", "privacy/index.html"}
    assert plain(there) <= plain(here)


@pytest.mark.parametrize("title, maker", [("Light", "Home"), ("Still", "Photo"), ("Room", "Rest & Co.")])
def test_a_song_may_be_called_what_the_page_says_anyway(world, tmp_path, title, maker):
    night = {**world["night"], "piece": {**world["night"]["piece"], "title": title, "maker": maker}}
    done, out = build(world, tmp_path, row={**ROW, "title": title, "titles_named": []}, facts=facts_of(night))
    assert done.returncode == 0, done.stdout + done.stderr[-600:]
    assert f'data-title="{title}"' in text_of(out / "PAGE") and f'data-title="{title}"' not in text_of(out / "QUIET")


@pytest.mark.parametrize("left", ['<p data-title="Light">', '<p class="title">Light</p>', '<b aria-label="Play “Light” by Rest &amp; Co.">', "<span>Rest &amp; Co.</span>", "<span>by Rest &amp; Co.</span>",
                                  "  by Rest & Co., CC BY 3.0\n",
                                  "2030-02-03  Light\n", "https://www.jamendo.com/track/1000001", "<audio>", "Music: JAMENDO"])
def test_any_part_of_the_credit_on_the_page_without_music_stops_the_build(world, made, left):
    import make_first
    from folders import Refused, files
    night = world["night"]
    piece = {**night["piece"], "title": "Light", "maker": "Rest & Co."}
    page = {path: raw.replace(b"The Door Left Open", b"Light").replace(b"Sample Ensemble", b"Rest &amp; Co.") for path, raw in files(made / "PAGE").items()}
    record = {**night, "piece": piece, "recording": {**night["recording"], "address": JAMENDO}}
    quiet = files(made / "QUIET")
    make_first.check_music(page, quiet, record)
    for path in ("index.html", f"{DAY}/index.html", "LICENCES.txt"):
        with pytest.raises(Refused) as stop:
            make_first.check_music(page, {**quiet, path: quiet[path] + left.encode()}, record)
        assert stop.value.code == "credit_left"


def test_hidden_names_nothing_real(made):
    path = seals(made)["hidden"]
    assert re.fullmatch(r"[0-9a-f]{32}", path)
    for name in ("HIDDEN", "HIDDEN-QUIET"):
        # The privacy page names the companies on purpose; its addresses are held like all others.
        note = made / name / "privacy/index.html"
        said = note.read_text("utf-8") if note.exists() else ""
        assert set(re.findall(r"https?://([^/\"' ;)]+)", said)) <= {"readmeproject.app", "example.com"}
        text = text_of(made / name).replace(said, "")
        front = (made / name / "index.html").read_text()
        assert path not in front and "Lantern" not in front and 'content="noindex"' in front
        assert 'content="noindex"' in (made / name / path / "index.html").read_text()
        assert set(re.findall(r"https?://([^/\"' ;)]+)", text)) <= {"readmeproject.app", "example.com"}
        assert "jamendo" not in text.lower() and "unsplash" not in text.lower() and DAY not in text.replace(f'datetime="{DAY}"', "")
        assert 'X-Robots-Tag "noindex' in (made / name / ".htaccess").read_text()
    assert f'src="/{path}/tone.m4a"' in text_of(made / "HIDDEN") and "<audio" not in text_of(made / "HIDDEN-QUIET")
    assert not (made / f"HIDDEN-QUIET/{path}/tone.m4a").exists()


def test_hidden_with_the_real_track(world, made, tmp_path):
    """With --hidden-track the hidden page streams the trial's track from its source with the whole credit. All else stays invented, and no copy lies in the folder."""
    from local_server import StandIn
    Apache = apache_class()
    done, out = build(world, tmp_path, extra=("--hidden-track",))
    assert done.returncode == 0, done.stdout + done.stderr
    path = seals(out)["hidden"]
    assert "hidden address: new (not from the setting)" in done.stdout and path not in done.stdout
    page, text, quiet = (out / "HIDDEN" / path / "index.html").read_text(), text_of(out / "HIDDEN"), text_of(out / "HIDDEN-QUIET")
    # The privacy page names the companies on purpose; its addresses are held like all others.
    note = (out / "HIDDEN/privacy/index.html").read_text()
    assert set(re.findall(r"https?://([^/\"' ;)]+)", note)) <= {"readmeproject.app", "example.com"}
    text = text.replace(note, "")
    for part in ("The Door Left Open", "Sample Ensemble", ">Jamendo<", "CC BY 3.0", "https://creativecommons.org/licenses/by/3.0/", "https://www.jamendo.com/track/1000001", JAMENDO.replace("&", "&amp;")):
        assert part in page and part not in quiet
    assert "Sample Ensemble" in (out / "HIDDEN/LICENCES.txt").read_text()
    assert 'content="noindex"' in page and "unsplash" not in text.lower() and "github.com" not in text and f"/{path}/photograph.webp" in page
    assert "Lantern" in page and path not in (out / "HIDDEN/index.html").read_text()
    assert not [name for name in (out / "HIDDEN").rglob("*") if name.suffix in {".m4a", ".mp3", ".ogg"}]
    assert "media-src https://prod-1.storage.jamendo.com;" in (out / "HIDDEN/.htaccess").read_text()
    others, site = StandIn(0), Apache(out / "HIDDEN", free_port())
    try:
        code, line = live(out, "HIDDEN", site, others)
        assert code == 0 and "music=ok" in line and "licence=ok" in line, line
        others.wrong = {JAMENDO: {"status": 404}}
        assert "upload HIDDEN-QUIET" in live(out, "HIDDEN", site, others)[1]
    finally:
        site.stop()
        others.stop()


def test_hidden_is_a_drawn_page(made):
    """The hidden page shows the branch's own drawing of a generated picture, so that its two files meet the host and the iPhone first."""
    path = seals(made)["hidden"]
    for name in ("HIDDEN", "HIDDEN-QUIET"):
        page, folder = (made / name / path / "index.html").read_text(), made / name / path
        assert 'data-picture="template"' in page and "data-fallback" not in page
        for attribute, stem, ending in (("data-file", "drawing", "bin"), ("data-ink", "drawing-ink", "webp")):
            file = re.search(rf'{attribute}="/{path}/({stem}(?:\.[0-9a-f]{{10}})?\.{ending})"', page)[1]
            assert (folder / file).stat().st_size > 1000
        assert list((made / name / "a").glob("engraving.*.js")) and (folder / "photograph.webp").stat().st_size > 1000


def test_the_hidden_page_stays_at_its_address(world, tmp_path):
    """--keep-hidden: PAGE and QUIET once more with the hidden page in them. Nobody is led there, and the other two folders are as without it."""
    from local_server import StandIn
    Apache = apache_class()
    assert build(world, tmp_path / "no", extra=("--keep-hidden",))[0].returncode == 2
    done, out = build(world, tmp_path / "yes", extra=("--hidden-track", "--keep-hidden"))
    assert done.returncode == 0, done.stdout + done.stderr
    path = seals(out)["hidden"]
    tree = lambda name: {file.relative_to(out / name).as_posix(): file.read_bytes() for file in (out / name).rglob("*") if file.is_file()}
    for name, source in (("PAGE", "HIDDEN"), ("QUIET", "HIDDEN-QUIET")):
        both, plain, hidden = tree(name + "-AND-HIDDEN"), tree(name), tree(source)
        assert all(both[file] == raw for file, raw in plain.items())
        assert {file for file in both if file.startswith(path)} == {file for file in hidden if file.startswith(path)} != set()
        assert all(both[file] == raw for file, raw in hidden.items() if file.startswith(path))
        assert not any(path in raw.decode("utf-8", "replace") for file, raw in both.items() if not file.startswith(path))
        assert not any(file.startswith(path) for file in plain)
    assert "jamendo" not in text_of(out / "QUIET-AND-HIDDEN").lower() and "<audio" not in text_of(out / "QUIET-AND-HIDDEN")
    others, site = StandIn(0), Apache(out / "PAGE-AND-HIDDEN", free_port())
    try:
        for name, state in (("PAGE-AND-HIDDEN", "with_bar"), ("QUIET-AND-HIDDEN", "without_bar"), ("PAGE", "gone"), ("QUIET", "gone"), ("HIDDEN", "with_bar"), ("HIDDEN-QUIET", "without_bar")):
            site.put(out / name)
            code, line = live(out, name, site, others)
            assert code == 0 and f"hidden={state}" in line and path not in line, line
        site.put(out / "PAGE-AND-HIDDEN")
        assert live(out, "HIDDEN", site, others)[0] == 1
        code, line = live(out, "PAGE", site, others)
        assert code == 1 and "the hidden page is still up" in line, line
        others.wrong = {JAMENDO: {"status": 404}}
        assert "upload QUIET-AND-HIDDEN" in live(out, "PAGE-AND-HIDDEN", site, others)[1]
    finally:
        site.stop()
        others.stop()


def test_the_hidden_address_can_be_kept(world, tmp_path):
    """--hidden-path takes the address of an earlier build, and nothing that somebody could guess or that leads out of the folder."""
    path = "0123456789abcdef" * 2
    done, out = build(world, tmp_path / "kept", extra=("--hidden-path", path))
    assert done.returncode == 0 and "hidden address: set (not shown)" in done.stdout and path not in done.stdout, done.stdout + done.stderr
    assert seals(out)["hidden"] == path and (out / "HIDDEN" / path / "index.html").is_file() and (out / "HIDDEN-QUIET" / path / "index.html").is_file()
    for wrong in ("music", "../" + path, path.upper()):
        done, out = build(world, tmp_path / "wrong", extra=("--hidden-path", wrong))
        assert done.returncode == 2 and "refused: hidden_path the hidden path" in done.stdout and not out.exists(), done.stdout + done.stderr


def test_an_invented_photograph_is_not_ready(world, tmp_path):
    """The half of make_half.py --src invented builds a rehearsal, and the tool says that it may not go public."""
    import make_half
    words = "NOT READY TO GO PUBLIC: the photograph's address is invented"
    half = changed(world["half"], make_half.INVENTED_SRC, "half", "src")
    assert words in build(world, tmp_path / "invented", half=half)[0].stdout
    real = changed(world["half"], make_half.INVENTED_SRC.replace("photo-0000000000000-", "photo-1500000000000-"), "half", "src")
    done, _ = build(world, tmp_path / "real", half=real)
    assert done.returncode == 0 and words not in done.stdout


def test_the_note_is_looked_for_at_privacy():
    from make_first import note_on
    from make_first import NOTES
    notes = [NOTES[True], NOTES[False]]
    site = lambda note, link='<a id="privacy" href="/privacy/">Privacy</a>': {f"{DAY}/index.html": link.encode(), "privacy/index.html": f"<h1>Privacy</h1><p>{note}</p>".encode()}
    assert note_on(site(notes[0]), DAY, True) and note_on(site(notes[1]), DAY, False)
    assert not note_on(site(notes[1]), DAY, True) and not note_on(site(notes[0]), DAY, False)
    assert not note_on(site(notes[0], "<a>Privacy</a>"), DAY, True) and not note_on({f"{DAY}/index.html": b'<a href="/privacy/">'}, DAY, True)
    # The link shows on a night with music (Jamendo API terms 3.1); a night without needs none, but its note.
    assert note_on(site(notes[1], ""), DAY, False) and not note_on(site(notes[0], ""), DAY, True)


def test_a_page_with_music_links_the_privacy_note_by_itself(made):
    facts = seals(made)
    assert facts["note_on_page"] is True
    assert f'href="/privacy/?from={DAY}"' in (made / "PAGE" / DAY / "index.html").read_text("utf-8")
    assert 'href="/privacy/' not in (made / "QUIET" / DAY / "index.html").read_text("utf-8")


def test_the_client_id_comes_from_its_file_and_is_not_shown(monkeypatch, tmp_path, capsys):
    import make_first
    monkeypatch.setenv("JAMENDO_CLIENT_ID", "")
    monkeypatch.setattr(make_first, "CLIENT_ID", tmp_path / "none")
    with pytest.raises(make_first.Refused):
        make_first.take_client_id()
    (tmp_path / "id").write_text("inventedid\n")
    monkeypatch.setattr(make_first, "CLIENT_ID", tmp_path / "id")
    make_first.take_client_id()
    assert os.environ["JAMENDO_CLIENT_ID"] == "inventedid" and "inventedid" not in "".join(capsys.readouterr())


HALF_PHOTO = Path(os.environ["LAUNCH_HALF_PHOTO"]) if os.environ.get("LAUNCH_HALF_PHOTO") else None


def has_past_edition(day="2026-12-17") -> bool:
    """The real edition of a past night is in this checkout's full history (a shallow clone has no manifest of it)."""
    done = subprocess.run(["git", "log", "--format=%H", "--", "assets/pulse_manifest.json"], cwd=REPO, capture_output=True, text=True)
    for commit in done.stdout.split()[:400]:
        shown = subprocess.run(["git", "show", f"{commit}:assets/pulse_manifest.json"], cwd=REPO, capture_output=True, text=True).stdout
        if f'"date": "{day}"' in shown:
            return True
    return False


needs_past_edition = pytest.mark.skipif(not has_past_edition(), reason="this checkout has no full history of the edition of 2026-12-17")


@needs_past_edition
@pytest.mark.skipif(HALF_PHOTO is None or not HALF_PHOTO.is_file(), reason="set LAUNCH_HALF_PHOTO to the edition's photograph to prove this")
def test_the_half_of_a_past_night(tmp_path):
    """make_half.py finds the plan that gives main's real plate, and refuses another photograph."""
    from make_first import generated_picture
    (tmp_path / "other.webp").write_bytes(generated_picture())
    for number, (photo, code) in enumerate(((HALF_PHOTO, 0), (tmp_path / "other.webp", 2))):
        out = tmp_path / f"half{number}.json"
        done = tool_run([sys.executable, str(HERE / "make_half.py"), "2026-12-17", "--photo", str(photo), "--src", "invented", "--out", str(out), "--repo", str(REPO), "--branch", COMMIT],
                              capture_output=True, text=True, env=PLAIN)
        assert done.returncode == code and out.exists() == (code == 0) and ("REHEARSAL ONLY" in done.stdout) == (code == 0), done.stdout + done.stderr


@needs_past_edition
def test_the_photographs_address_from_the_store(tmp_path):
    """--addresses takes the night's address only when its number is that of the photograph in main's feed."""
    import make_half
    entry = {"date": DAY, "image_url": "https://unsplash.com/photos/abc-DEF_123"}
    src = "https://images.unsplash.com/photo-1500000000000-0123456789ab?ixid=invented"
    path = tmp_path / "addresses.json"
    path.write_text(json.dumps({DAY: {"number": "abc-DEF_123", "src": src}}))
    assert make_half.stored_address(path, DAY, entry) == src
    for day, other, word in ((DAY, {**entry, "image_url": "https://unsplash.com/photos/another-one"}, "another photograph"), (DAY, {**entry, "image_url": None}, "another photograph"), ("2030-02-05", entry, "no address")):
        with pytest.raises(make_half.Refused, match=word):
            make_half.stored_address(path, day, other)
    # The whole tool with the real feed: the number is compared before anything is drawn, and neither way and both ways are wrong use.
    path.write_text(json.dumps({"2026-12-17": {"number": "not-this-one", "src": src}}))
    call = [sys.executable, str(HERE / "make_half.py"), "2026-12-17", "--photo", str(tmp_path / "none"), "--out", str(tmp_path / "half.json"), "--repo", str(REPO), "--branch", COMMIT]
    for words, said in ((["--addresses", str(path)], "another photograph"), ([], "required"), (["--addresses", str(path), "--src", "invented"], "not allowed")):
        done = tool_run([*call, *words], capture_output=True, text=True, env=PLAIN)
        assert done.returncode == 2 and said in done.stdout + done.stderr and "images.unsplash" not in done.stdout + done.stderr and not (tmp_path / "half.json").exists(), done.stdout + done.stderr


def without(value, *path):
    value = json.loads(json.dumps(value))
    place = value
    for key in path[:-1]:
        place = place[key]
    del place[path[-1]]
    return value


def changed(value, new, *path):
    value = json.loads(json.dumps(value))
    place = value
    for key in path[:-1]:
        place = place[key]
    place[path[-1]] = new
    return value


def test_refusals(world, tmp_path):
    facts = facts_of(world["night"])
    share = changed(changed(facts, "CC BY-SA 3.0", "piece", "licence"), "https://creativecommons.org/licenses/by-sa/3.0/", "piece", "licence_url")
    cases = [
        ("missing", {"facts": without(facts, "piece", "maker")}), ("missing", {"facts": without(facts, "recording", "stream_url")}),
        ("missing", {"facts": changed(facts, None, "recording", "loudness")}), ("missing", {"row": without(ROW, "track_id")}),
        ("licence", {"facts": share}), ("licence", {"facts": changed(facts, "CC BY 4.0", "piece", "licence")}),
        ("chosen", {"row": {**ROW, "reason": "none_fits"}}), ("invented", {"row": {**ROW, "invented": True}}),
        ("no row", {"row": {**ROW, "date": "2030-02-09"}}), ("two rows", {"row": [ROW, ROW]}),
        ("another track", {"row": {**ROW, "track_id": "5"}}), ("another title", {"row": {**ROW, "title": "Morning"}}),
        ("another word", {"facts": changed(facts, "Harbour", "piece", "word")}),
        ("recording", {"facts": changed(facts, JAMENDO.replace("1000001", "5"), "recording", "stream_url")}),
    ]
    for number, (why, change) in enumerate(cases):
        done, out = build(world, tmp_path / str(number), **change)
        assert (done.returncode, out.exists()) == (2, False) and "refused" in done.stdout and why in done.stdout, (why, done.stdout, done.stderr[-600:])
        assert len(done.stdout.splitlines()) == 1


def test_private_words(world, tmp_path):
    maker = "The lanternwick Trio"
    done, out = build(world, tmp_path / "1", facts=changed(facts_of(world["night"]), maker, "piece", "maker"))
    assert done.returncode == 2 and "private word" in done.stdout and not out.exists()
    done, out = build(world, tmp_path / "2", row={**ROW, "unsaid": "A light kept for whoever comes late."})
    assert done.returncode == 2 and "private" in done.stdout and not out.exists()


def test_record_against_main(world, tmp_path):
    done, out = build(world, tmp_path / "1", half=changed(world["half"], "e" * 20, "publication_id"))
    assert done.returncode == 2 and "record" in done.stdout and not out.exists()
    night = json.loads(json.dumps(world["night"]))
    (tmp_path / "record.json").write_text(json.dumps(changed(night, "Harbour Light", "photo", "name")))
    done, out = build(world, tmp_path / "2", extra=("--record", str(tmp_path / "record.json")))
    assert done.returncode == 2 and "feed" in done.stdout
    (tmp_path / "record.json").write_text(json.dumps(night))
    done, out = build(world, tmp_path / "4", extra=("--record", str(tmp_path / "record.json")))
    assert done.returncode == 2 and "other plates" in done.stdout
    (tmp_path / "record.json").write_text(json.dumps({**night, "plates": world["plates"]}))
    done, out = build(world, tmp_path / "3", extra=("--record", str(tmp_path / "record.json")))
    assert done.returncode == 0, done.stdout + done.stderr


def test_out_in_a_checkout(world, tmp_path):
    done, out = build(world, tmp_path, out=world["root"] / "out")
    assert done.returncode == 2 and "git" in done.stdout and not out.exists()


def test_no_network_without_live(world, tmp_path):
    # Code of the branch that tries to leave this Mac is stopped by the tool itself, not by the test.
    script = f"import sys; sys.path.insert(0, {str(HERE)!r}); import make_first, socket; make_first.no_network(); socket.create_connection(('127.0.0.1', 9), 1)"
    done = tool_run([sys.executable, "-c", script], capture_output=True, text=True, env=PLAIN)
    assert done.returncode != 0 and "the network is closed" in done.stderr and "ConnectionRefused" not in done.stderr
    done, _ = build(world, tmp_path, extra=("--live",))
    assert done.returncode == 2 and "facts" in done.stdout
    import make_first
    import inspect
    source = inspect.getsource(make_first.make)
    assert source.index("options.facts.write_text") > source.index("for name in facts[\"seals\"]:")


def test_a_branch_that_does_wrong_is_stopped(world, tmp_path):
    """The tool trusts no builder: one that asks the network, leaves the music on the quiet page or names another host gives no folder."""
    root, page = world["root"], "src/sound/listen_page.py"
    for branch, old, new, word in (
            ("talks", "SITE = ", "import socket\nsocket.create_connection(('127.0.0.1', 9), 1)\nSITE = ", "the network is closed"),
            ("loud", "if str(night.date) in without_music or ", "if ", "without music still holds"),
            ("strange", '<link rel="icon"', '<link rel="help" href="https://strange.example/"><link rel="icon"', "another host")):
        git(root, "checkout", "-q", "-b", branch, "main")
        text = (root / page).read_text()
        assert old in text
        (root / page).write_text(text.replace(old, new, 1))
        git(root, "commit", "-qam", branch)
        git(root, "checkout", "-q", "main")
        done, out = build(world, tmp_path / branch, extra=("--branch", branch))
        assert done.returncode == 2 and word in done.stdout and not out.exists(), done.stdout + done.stderr[-500:]


def test_the_facts_from_jamendo(world, tmp_path):
    """--live goes through the branch's own check of the track; a refusal there gives no facts, and the tool writes the file only when all its checks have passed."""
    script = f"""import sys, json, pathlib
sys.path[:0] = [{str(HERE)!r}, {str(world["root"])!r}]
import make_first
from src.sound import jamendo
live = {{"id": "1000001", "title": "The Door Left Open", "maker_id": "77", "seconds": 223, "licence_url": sys.argv[1], "maker": "Sample Ensemble",
        "url": "https://www.jamendo.com/track/1000001", "stream_url": {JAMENDO!r}, "tags": set(), "lang": "", "gender": "", "vocalinstrumental": "instrumental",
        "lyrics": False, "facts": {{}}, "loudness": [50] * 120}}
class Fake:
    live_track = lambda self, number: live
    stream_ok = lambda self, number: True
jamendo.client_from_environment = Fake
facts = make_first.ask_jamendo({{"track_id": "1000001", "title": "The Door Left Open", "maker_id": "77"}}, {DAY!r}, "Lantern")
pathlib.Path(sys.argv[2]).write_text(json.dumps(facts))"""
    for licence, good in (("https://creativecommons.org/licenses/by/3.0/", True), ("https://creativecommons.org/licenses/by-nd/3.0/", False)):
        path = tmp_path / f"{good}.json"
        done = tool_run([sys.executable, "-c", script, licence, str(path)], capture_output=True, text=True, env=PLAIN)
        assert path.exists() == good and (done.returncode == 0) == good, done.stderr[-600:]
        if good:
            made, out = build(world, tmp_path / "built", facts=json.loads(path.read_text()))
            assert made.returncode == 0, made.stdout
        else:
            assert "licence" in done.stderr


def test_a_heavy_page_is_not_ready(world, made, tmp_path):
    """Over the contract's 400 kB the folders are made, and the tool says that the page is not ready."""
    root = world["root"]
    style = root / "src/sound/assets/page.css"
    git(root, "checkout", "-q", "-b", "heavy", "main")
    style.write_text(style.read_text() + "".join(f".x{number}{{color:#{number:06x}}}\n" for number in range(24_000)))
    git(root, "commit", "-qam", "heavy")
    git(root, "checkout", "-q", "main")
    done, heavy = build(world, tmp_path, extra=("--branch", "heavy"))
    assert done.returncode == 0 and "NOT READY TO GO PUBLIC: the page is over the contract's 400 kB" in done.stdout, done.stdout + done.stderr[-500:]
    # The limit still reads the size on disk; the line gives the size as sent beside it.
    assert seals(made)["picture"]["bytes"] < 400_000
    picture = seals(heavy)["picture"]
    assert picture["disk_bytes"] > 400_000 > picture["bytes"]
    assert re.search(r"page \d+ kB as sent \(\d+ kB on disk\) without photograph and music", done.stdout), done.stdout


def verify(out, name, seal):
    return tool_run([sys.executable, str(HERE / "make_first.py"), "verify", str(out), name, seal], capture_output=True, text=True, env=PLAIN)


def test_touch_gives_every_file_the_present_time(made, tmp_path):
    """The host keeps old copies by the time of a file, so a folder gets new times directly before its upload. Its seal stays."""
    out = tmp_path / "out"
    shutil.copytree(made, out)
    for path in (out / "QUIET").rglob("*"):
        os.utime(path, (1, 1))
    before = time.time() - 2
    touch = lambda folder: tool_run([sys.executable, str(HERE / "make_first.py"), "touch", str(folder)], capture_output=True, text=True, env=PLAIN)
    done = touch(out / "QUIET")
    files = [path for path in (out / "QUIET").rglob("*") if path.is_file()]
    assert done.returncode == 0 and f"{len(files)} files" in done.stdout, done.stdout + done.stderr
    assert all(path.stat().st_mtime >= before for path in files) and (out / "QUIET/.htaccess") in files
    assert verify(out, "QUIET", seals(out)["seals"]["QUIET"]).returncode == 0
    (tmp_path / "else").mkdir()
    (tmp_path / "else/notes.txt").write_text("x")
    assert touch(tmp_path / "else").returncode == 2 and touch(tmp_path / "none").returncode == 2
    (out / "QUIET/link").symlink_to(tmp_path / "else/notes.txt")
    assert touch(out / "QUIET").returncode == 2


def test_verify(made, tmp_path):
    out = tmp_path / "out"
    shutil.copytree(made, out)
    own = seals(out)["seals"]
    assert verify(out, "PAGE", own["PAGE"]).returncode == 0
    wrong = verify(out, "HIDDEN", own["PAGE"])
    assert wrong.returncode == 2 and "wrong folder" in wrong.stdout
    (out / "PAGE/.DS_Store").write_bytes(b"x")
    assert "unknown file: .DS_Store" in verify(out, "PAGE", own["PAGE"]).stdout
    (out / "PAGE/.DS_Store").unlink()
    (out / f"PAGE/{DAY}/notes.txt").write_text("x")
    assert verify(out, "PAGE", own["PAGE"]).returncode == 2
    (out / f"PAGE/{DAY}/notes.txt").unlink()
    with (out / "PAGE/index.html").open("a") as page:
        page.write(" ")
    assert "not as it was sealed" in verify(out, "PAGE", own["PAGE"]).stdout


def photograph_with_a_disc(path):
    pixels = Image.new("RGB", (600, 400), (20, 20, 20))
    for x in range(260, 340):
        for y in range(120, 200):
            pixels.putpixel((x, y), (250, 240, 200))
    pixels.save(path)


needs_see = pytest.mark.skipif(importlib.util.find_spec("src.sound.see") is None, reason="this checkout has no src/sound/see.py, which the facts task reads")


@needs_see
def test_facts_says_when_it_is_not_sure_and_writes_nothing(tmp_path):
    """A release that is not sure of any photograph (see.CHOSEN is None) writes no file, says so, and is not a failure."""
    photo = tmp_path / "photo.png"
    photograph_with_a_disc(photo)
    done = tool_run([sys.executable, str(HERE / "make_first.py"), "facts", str(photo), str(tmp_path / "facts.json"), "--repo", str(REPO)],
                          capture_output=True, text=True, env=PLAIN)
    assert done.returncode == 0 and done.stdout.strip() == "facts: none (not sure)", done.stdout + done.stderr
    assert not (tmp_path / "facts.json").exists()
    missing = tool_run([sys.executable, str(HERE / "make_first.py"), "facts", str(tmp_path / "none.png"), str(tmp_path / "facts.json"), "--repo", str(REPO)],
                             capture_output=True, text=True, env=PLAIN)
    assert missing.returncode == 2 and "photograph is missing" in missing.stdout


@needs_see
def test_facts_writes_the_json_that_photo_facts_reads(monkeypatch, tmp_path):
    import argparse
    monkeypatch.syspath_prepend(str(HERE))
    monkeypatch.syspath_prepend(str(REPO))
    import make_first
    from src.sound import see
    from src.sound.space import PhotoFacts
    monkeypatch.setattr(see, "CHOSEN", "blobs")
    photo = tmp_path / "photo.png"
    photograph_with_a_disc(photo)
    answer = make_first.facts(argparse.Namespace(photo=photo, out=tmp_path / "facts.json", repo=REPO))
    assert answer == f"facts: {tmp_path / 'facts.json'}"
    given = json.loads((tmp_path / "facts.json").read_text())
    assert set(given) == {"focus", "keep", "tones"}
    # the form that make_first --photo-facts reads
    found = PhotoFacts(focus=tuple(given["focus"]), keep=tuple(map(tuple, given["keep"])), tones=tuple(given["tones"]))
    assert found.keep[0][0] <= 260 / 600 and found.keep[0][2] >= 340 / 600


# check_live.py


@pytest.fixture()
def host(made):
    from local_server import StandIn
    Apache = apache_class()
    others, site = StandIn(0), Apache(made / "PAGE", free_port())
    yield site, others
    site.stop()
    others.stop()


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def live(out, name, site, others, *extra, pace="0"):
    done = tool_run([sys.executable, str(HERE / "check_live.py"), str(out), name, "--local", site.base, "--stand-in", others.base, "--pace", pace, *extra],
                          capture_output=True, text=True, env=PLAIN)
    assert len(done.stdout.splitlines()) == 1, done.stdout + done.stderr
    return done.returncode, done.stdout


def test_live_ok(made, host):
    site, others = host
    code, line = live(made, "PAGE", site, others)
    assert code == 0 and line.startswith("live=ok") and "music=ok" in line and "licence=ok" in line, line
    asked = [address for _, address, _ in others.asked]
    assert JAMENDO in asked and any("unsplash.com/photos/" in address for address in asked)


def test_live_faults(made, host):
    site, others = host
    page, track = site.root / DAY / "index.html", "https://www.jamendo.com/track/1000001"

    def says(wrong, code, *words):
        others.wrong = wrong
        got, line = live(made, "PAGE", site, others)
        assert got == code and all(word in line for word in words), line

    says({JAMENDO: {"status": 404}}, 1, "live=fault", "music=gone", "QUIET")
    says({JAMENDO: {"status": 200, "type": "text/html"}}, 1, "music=gone")
    says({JAMENDO: {"status": 503}}, 3, "live=unsure", "music=no_answer")
    says({track: {"body": '<a href="https://creativecommons.org/licenses/by-nc-nd/3.0/">'}}, 1, "licence=changed")
    says({track: {"body": "<div id=app></div>"}}, 3, "licence=no_key")  # no key in PLAIN: the line names the missing key, not only "not read"
    says({track: {"status": 301, "type": "text/html", "body": "", "location": "/track/1000001/the-door"}}, 0, "licence=ok")
    says({track: {"status": 404}}, 1, "jamendo.com/track")
    says({"https://creativecommons.org/licenses/by/3.0/": {"status": 429}}, 3, "live=unsure")
    others.wrong = {}
    was = page.read_bytes()
    page.write_bytes(b"<title>Checking your browser before accessing</title>")
    assert live(made, "PAGE", site, others)[0] == 3
    page.write_bytes(was + b" ")
    assert (1, True) == (lambda answer: (answer[0], f"/{DAY}/" in answer[1]))(live(made, "PAGE", site, others))
    page.unlink()
    assert live(made, "PAGE", site, others)[0] == 1
    page.write_bytes(was)
    rules = (site.root / ".htaccess").read_text()
    (site.root / ".htaccess").write_text(rules.replace("RewriteRule ^ / [R=302", "RewriteRule ^ /LICENCES.txt [R=302"))
    assert "lost address" in live(made, "PAGE", site, others)[1]
    (site.root / ".htaccess").write_text("")
    code, line = live(made, "PAGE", site, others)
    assert code == 1 and "rules" in line


def test_only_an_icon_may_come_back_packed_again():
    from check_live import Answer, Check
    icon, plate, webp = f"{DAY}/tab-64.0123456789.png", f"{DAY}/plate.0123456789.webp", b"RIFF\x10\0\0\0WEBPVP8 "

    def faults(path, body):
        check = Check({path: b"ours"}, {"date": DAY, "hidden": "x", "hidden_track": False}, "QUIET", SimpleNamespace(twice=lambda address: Answer(200, {}, body)))
        check.own_files()
        return check.faults
    assert not faults(icon, webp) and not faults(plate, b"ours")
    assert faults(plate, webp) and faults(icon, b"<title>Not found</title>") and faults(icon, b"RIFF\x10\0\0\0WAVEfmt ")


def test_live_inside_a_site_with_other_nights(made, host, tmp_path):
    """The night's own files are held against the seal, the three that speak for the whole site against the site that went up."""
    site, others = host
    whole = tmp_path / "whole"
    shutil.copytree(made / "PAGE", whole)
    music = json.loads((made / "SEALS.json").read_text())["music"]
    others.wrong = {music[name]: {"status": 503} for name in ("address", "url", "licence_url")}
    assert live(made, "PAGE", site, others)[0] == 3
    assert live(made, "PAGE", site, others, "--in", str(whole))[0] == 0  # a silent source is no fault of ours
    others.wrong = {}
    (whole / "LICENCES.txt").write_text("another night's piece\n" + (whole / "LICENCES.txt").read_text())
    (site.root / "LICENCES.txt").write_bytes((whole / "LICENCES.txt").read_bytes())
    code, line = live(made, "PAGE", site, others)
    assert code == 1 and "LICENCES.txt" in line, line
    code, line = live(made, "PAGE", site, others, "--in", str(whole))
    assert code == 0 and line.startswith("live=ok"), line
    (site.root / DAY / "index.html").write_bytes((site.root / DAY / "index.html").read_bytes() + b" ")
    assert live(made, "PAGE", site, others, "--in", str(whole))[0] == 1
    (whole / "privacy/index.html").unlink()
    done = tool_run([sys.executable, str(HERE / "check_live.py"), str(made), "PAGE", "--local", site.base, "--stand-in", others.base, "--pace", "0", "--in", str(whole)], capture_output=True, text=True, env=PLAIN)
    assert done.returncode == 2 and "--in" in done.stdout


def test_with_the_key_an_answer_that_names_no_licence_is_not_read(made, host):
    """With the key, an unreadable Jamendo answer is "not read" (exit 3), never "no_key"; the key itself is never printed."""
    site, others = host
    others.wrong = {"https://api.jamendo.com/v3.0/tracks/?client_id=inventedkey&format=json&id=1000001": {"body": "not json"}}
    done = tool_run([sys.executable, str(HERE / "check_live.py"), str(made), "PAGE", "--local", site.base, "--stand-in", others.base, "--pace", "0"],
                    capture_output=True, text=True, env={**PLAIN, "JAMENDO_CLIENT_ID": "inventedkey"})
    assert done.returncode == 3 and "licence=not_read" in done.stdout, done.stdout + done.stderr
    assert "inventedkey" not in done.stdout + done.stderr


def test_unknown_addresses_and_the_hosts_own_folder(made, host):
    """Every unknown address leads home, only the endings of our own files stay a 404, and .well-known is not ours to answer."""
    site, others = host
    page = site.root / ".htaccess"
    right = page.read_text()
    code, line = live(made, "PAGE", site, others)
    assert code == 0, line
    ending, known = r"!\.(js|", r"RewriteRule ^\.well-known/ - [L]"
    assert ending in right and known in right
    for wrong, words in ((right.replace(ending, r"!\.(php|js|"), "/index.php"), (right.replace(ending, r"!\.(12\.18|js|"), "/2026.12.18"),
                         (right.replace(ending, r"!\.(xx|"), "/nothing.js"), (right.replace("RewriteCond %{REQUEST_FILENAME} !-f", "RewriteCond %{REQUEST_FILENAME} !-f\n  RewriteCond %{REQUEST_FILENAME} !-d"), "/fonts/"),
                         (right.replace(known, "RewriteRule ^\\.well-known/ / [R=302,L]"), "/.well-known/")):
        assert wrong != right
        page.write_text(wrong)
        code, line = live(made, "PAGE", site, others)
        assert code == 1 and words in line, line
    page.write_text(right)
    # The host's own file there is the host's business.
    (site.root / ".well-known").mkdir()
    (site.root / ".well-known/index.html").write_text("the host")
    assert live(made, "PAGE", site, others)[0] == 0


def test_the_policy_names_two_outside_hosts():
    from check_live import policy_faults
    policy = "default-src 'self'; img-src 'self' https://images.unsplash.com; media-src https://prod-1.storage.jamendo.com; object-src 'none'"
    assert policy_faults(policy) == []
    assert policy_faults(policy.replace("https://prod-1.storage.jamendo.com", "'none'")) == []
    for more in ("https://upload.wikimedia.org", "https:", "*", "data:", "https://*.jamendo.com", "http://images.unsplash.com"):
        assert policy_faults(policy + "; connect-src " + more) == [more]
    assert policy_faults("") == ["no policy"]


def test_home_is_our_own_front_page():
    from check_live import Answer, leads_home
    for where, home in (("/", True), ("https://readmeproject.app/", True), ("http://127.0.0.1:8080/", True), ("https://example.com/", False), ("/a/", False), ("", False)):
        assert leads_home(Answer(302, {"location": where} if where else {})) == home, where
    assert not leads_home(Answer(200, {"location": "/"}))


def test_the_rules_leave_the_hosts_folder_alone(made):
    from check_live import well_known_is_the_hosts
    rules = (made / "PAGE/.htaccess").read_text()
    passes = "RewriteRule ^\\.well-known/ - [L]"
    assert well_known_is_the_hosts(rules) and passes in rules
    assert not well_known_is_the_hosts(rules.replace(passes, ""))


def test_a_dot_path_is_not_served(made, host):
    """403 and 404 both say that a path which we did not upload is not served; the host gives 403 itself. Content or a way home is a fault."""
    site, others = host
    page, git_rule, dot_rule = site.root / ".htaccess", 'RedirectMatch 404 "/\\.git"', "RewriteRule (^|/)\\. - [R=404,L]"
    right = page.read_text()
    assert git_rule in right and dot_rule in right
    assert live(made, "PAGE", site, others)[0] == 0
    page.write_text(right.replace(git_rule, 'RedirectMatch 403 "/\\.git"').replace(dot_rule, "RewriteRule (^|/)\\. - [F]"))
    code, line = live(made, "PAGE", site, others)
    assert code == 0 and "live=ok" in line, line
    page.write_text(right.replace(git_rule, "").replace(dot_rule, ""))
    code, line = live(made, "PAGE", site, others)
    assert code == 1 and "/.git/config answers 302" in line, line
    (site.root / ".git").mkdir()
    (site.root / ".git/config").write_text("content")
    code, line = live(made, "PAGE", site, others)
    assert code == 1 and "/.git/config answers 200" in line and "/.htaccess answers 200" in line, line


def test_a_cookie_is_named(made, host):
    """The host may set a cookie of its own. The line names it and is no fault; its value is never shown."""
    site, others = host
    assert "cookie=none" in live(made, "PAGE", site, others)[1]
    for name in ("PAGE", "HIDDEN-QUIET"):
        site.put(made / name)
        with open(site.root / ".htaccess", "a") as rules:
            rules.write('\nHeader always add Set-Cookie "visitor=secret1"\nHeader always add Set-Cookie "edge=secret2; Path=/"\n')
        code, line = live(made, name, site, others)
        assert code == 0 and "cookie=edge,visitor" in line and "secret" not in line, line


def test_an_old_copy_in_one_form_is_seen(made, host):
    """The host may keep an old page in gzip or brotli only. Each form is asked for and unpacked."""
    import gzip
    from check_live import BROTLI
    site, others = host
    right, page = (site.root / ".htaccess").read_text(), (site.root / DAY / "index.html").read_bytes()
    packers = {"gzip": gzip.compress}
    if BROTLI:
        packers["br"] = lambda raw: tool_run([BROTLI, "-c"], input=raw, check=True, capture_output=True).stdout
    for form, pack in packers.items():
        (site.root / ".htaccess").write_text(right + f"""
<IfModule mod_rewrite.c>
  RewriteCond %{{HTTP:Accept-Encoding}} ^{form}{END}
  RewriteRule ^{DAY}/{END} /packed.txt [L,E=PACKED:1,T=text/html]
</IfModule>
Header always set Content-Encoding {form} env=REDIRECT_PACKED
""")
        (site.root / "packed.txt").write_bytes(pack(page))
        code, line = live(made, "PAGE", site, others)
        assert code == 0 and "late=0" in line, line
        (site.root / "packed.txt").write_bytes(pack(page + b"old"))
        code, line = live(made, "PAGE", site, others)
        assert code == 1 and f"/{DAY}/ in {form} is an old copy" in line, line


class _Edge:
    """A public address with a clock of its own: old(path, form, now, count) says if this answer is the old copy."""

    def __init__(self, found, old, monkeypatch, answer):
        import check_live
        self.answer = answer or (lambda form, body: check_live.Answer(200, {}, body))
        self.found, self.old, self.now, self.asked, self.pace, self.local, self.cookies, self.count = found, old, 0.0, [], 1.0, None, {}, 0
        monkeypatch.setattr(check_live, "time", self)

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def twice(self, address, headers=None, most=0):
        self.now += 1
        path, form = address.removeprefix("https://readmeproject.app/"), (headers or {}).get("Accept-Encoding", "identity")
        path = path.split("?")[0]
        path = path + "index.html" if path == "" or path.endswith("/") else path
        self.asked.append((self.now, path, form))
        return self.answer(form, b"old" if self.old(path, form, self.now, len(self.asked)) else self.found[path])


def settle(made, monkeypatch, old, answer=None):
    from check_live import Check
    from folders import checked
    found, facts = checked(made, "QUIET")
    edge = _Edge(found, old, monkeypatch, answer)
    check = Check(found, facts, "QUIET", edge)
    check.pages()
    return check, edge


def test_an_old_copy_is_late_and_then_a_fault(made, monkeypatch):
    page = f"{DAY}/index.html"
    check, edge = settle(made, monkeypatch, lambda *_: False)
    rounds = [at for at, path, form in edge.asked if (path, form) == (page, "gzip")]
    assert not check.faults and check.late == 0 and len(rounds) == 3
    ends = [at for at, _, _ in edge.asked]
    assert sum(after - before >= 5 for before, after in zip(ends, ends[1:])) == 2
    assert {form for _, path, form in edge.asked if path == page} == {"identity", "gzip", "br"}
    # Late: one form is old for 100 seconds. Then three whole rounds must be right.
    check, edge = settle(made, monkeypatch, lambda path, form, now, _: path == page and form == "gzip" and now < 100)
    assert not check.faults and 85 <= check.late <= 110
    assert len([at for at, path, form in edge.asked if (path, form) == ("privacy/index.html", "br") and at > 100]) >= 3
    # An edge that gives the old copy once more in the third round starts the count again.
    seen = []
    check, edge = settle(made, monkeypatch, lambda path, form, now, _: (path, form) == (page, "br") and (seen.append(now) or len(seen) == 3))
    assert not check.faults and check.late > 0 and len(seen) >= 6
    # Old for good: a fault, not before five minutes and not long after.
    check, edge = settle(made, monkeypatch, lambda path, form, *_: (path, form) == (page, "br"))
    assert check.faults == [f"/{DAY}/ in br is an old copy or another page (200)"] and 300 <= edge.now < 340


def test_without_brotli_nothing_is_proven(made, monkeypatch):
    import check_live
    monkeypatch.setattr(check_live, "BROTLI", None)
    packed = lambda path, form, *_: False
    check, edge = settle(made, monkeypatch, packed, answer=lambda form, body: check_live.Answer(200, {"content-encoding": "br"} if form == "br" else {}, body))
    assert not check.faults and any("no brotli" in text for text in check.unsure)


def test_licence_by_the_interface(made, host):
    """With the client id in the environment the licence comes from Jamendo's own answer; the id is never printed."""
    site, others = host
    address = "https://api.jamendo.com/v3.0/tracks/?client_id=inventedid&format=json&id=1000001"
    right = {"license_ccurl": "http://creativecommons.org/licenses/by/3.0/", "artist_name": "Sample Ensemble"}

    def says(results, code, word):
        others.wrong = {address: {"type": "application/json", "body": json.dumps({"results": results})}}
        done = tool_run([sys.executable, str(HERE / "check_live.py"), str(made), "PAGE", "--local", site.base, "--stand-in", others.base, "--pace", "0"],
                              capture_output=True, text=True, env={**PLAIN, "JAMENDO_CLIENT_ID": "inventedid"})
        assert done.returncode == code and word in done.stdout and "inventedid" not in done.stdout + done.stderr, done.stdout
    says([right], 0, "licence=ok")
    says([{**right, "license_ccurl": "http://creativecommons.org/licenses/by-nd/3.0/"}], 1, "licence=changed")
    says([], 1, "licence=track_gone")


@pytest.mark.parametrize("first", ["/", "/privacy/?check=", "/2000-01-01/"])
def test_a_host_that_tests_its_visitors_proves_nothing_against_the_page(made, monkeypatch, first):
    """From the first page on, from the files on, or from the rules on: the test breaks each rule that the check knows. Nothing is asked after that part."""
    import check_live
    found, facts = check_live.checked(made, "QUIET")
    real, asked = {f"{check_live.SITE}/{path.removesuffix('index.html')}": body for path, body in found.items()}, []

    class Asker(check_live.Asker):
        def _ask(self, address, headers, most):
            asked.append(address.removeprefix(check_live.SITE))
            if any(path.startswith(first) if len(first) > 1 else path == first for path in asked):
                return check_live.Answer(403, {}, b"<title>Checking your browser before accessing</title>")
            return check_live.Answer(200, {}, real[address.split("?")[0]])
    monkeypatch.setattr(check_live.time, "sleep", lambda seconds: None)
    code, line = check_live.Check(found, facts, "QUIET", Asker(None, None, 0), ask_music=False).run()
    assert code == 3 and "live=unsure" in line and "| the host tests its visitors" in line, line
    assert f"/{facts['hidden']}/" not in asked


def test_the_text_of_a_refusal_is_read(monkeypatch):
    import check_live
    refusal = urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(b"<title>Checking your browser before accessing</title>"))
    asker = check_live.Asker(None, None, 0)
    asker.open = lambda request, timeout: (_ for _ in ()).throw(refusal)
    assert asker.get(check_live.SITE + "/").status == 403 and asker.tested


def test_removal(made, host):
    site, others = host
    assert live(made, "PAGE", site, others)[0] == 0
    site.put(made / "QUIET")
    others.asked.clear()
    code, line = live(made, "QUIET", site, others)
    assert code == 0 and "music=none" in line, line
    assert not any("jamendo" in address for _, address, _ in others.asked)
    assert live(made, "PAGE", site, others)[0] == 1
    for step, name in enumerate(("HIDDEN", "HIDDEN-QUIET")):
        others.asked.clear()
        site.put(made / name)
        code, line = live(made, name, site, others)
        assert code == 0 and ("music=tone" in line) == (step == 0), line
        assert {address for _, address, _ in others.asked} <= {"https://example.com/"}


def test_pace(made, host):
    from check_live import Asker
    site, others = host
    asker = Asker(site.base, others.base, pace=.3)
    for address in ("https://example.com/1", "https://example.com/2", "https://example.com/3"):
        asker.get(address)
    times = [at for at, _, _ in others.asked]
    assert all(after - before >= .29 for before, after in zip(times, times[1:]))
    assert all("name" not in agent and "egm" not in agent.lower() for agent in (headers["User-Agent"] for _, _, headers in others.asked))
    assert Asker(None, None).pace >= 1


def test_local_modes_refuse_other_hosts(made):
    for tool, words in (("check_live.py", ("--local", "https://readmeproject.app", "--stand-in", "http://127.0.0.1:1")),
                        ("check_live.py", ("--local", "http://127.0.0.1:1", "--stand-in", "http://example.com")),
                        ("check_live.py", ("--local", "http://127.0.0.1:1")), ("check_live.py", ("--pace", "0")),
                        ("visitors.py", ("--local", "http://127.0.0.1.example.com:80"))):
        done = tool_run([sys.executable, str(HERE / tool), str(made), "PAGE", *words], capture_output=True, text=True, env=PLAIN)
        assert done.returncode == 2, (tool, words, done.stdout)


# visitors.py


def visit(out, name, *words):
    return tool_run([sys.executable, str(HERE / "visitors.py"), str(out), name, *words], capture_output=True, text=True, env=PLAIN)


def test_visitors(made, host):
    site, others = host
    done = visit(made, "PAGE", "--local", site.base, "--steps", "2,5")
    assert done.returncode == 0 and done.stdout.count("errors=0") == 2, done.stdout + done.stderr
    assert not others.asked
    next((site.root / "a").glob("page.*.css")).write_text("broken")
    done = visit(made, "PAGE", "--local", site.base, "--steps", "2,5")
    assert done.returncode == 1 and "visitors=2 " in done.stdout and "visitors=5 " not in done.stdout and "other bytes" in done.stdout


def test_visitors_on_the_host_needs_the_lead(made):
    assert visit(made, "PAGE").returncode == 2
    assert visit(made, "PAGE", "--host").returncode == 2
    for steps in ("10,50,201", "10,50,200", "10,51", "50,10", "0"):
        done = visit(made, "PAGE", "--host", "--rules", "read on a day, at an address", "--steps", steps)
        assert done.returncode == 2


def test_visitors_wait_two_minutes_on_the_host():
    import visitors
    assert visitors.PAUSE >= 120 and visitors.MOST_ON_THE_HOST == 50


def test_note():
    parts = (HERE / "PRIVACY-NOTE.md").read_text("utf-8").split("\n> ")[1:]
    assert len(parts) == 2
    for part in parts:
        assert 10 < len(part.split("\n")[0].split()) <= 70
    assert "Jamendo" in parts[0] and "Jamendo" not in parts[1]



# The rules of the port: where each setting comes from


def tool_env(**changes):
    env = dict(PLAIN)
    for name, value in changes.items():
        env.pop(name, None) if value is None else env.__setitem__(name, value)
    return env


def test_the_repo_default_is_the_checkout_the_tool_lives_in():
    import make_first
    assert make_first.REPO == Path(make_first.__file__).resolve().parents[2] == ROOT
    assert make_first.HERE == HERE


def test_the_hidden_path_comes_from_the_flag_then_the_environment_then_chance():
    import make_first
    first, second = "a" * 32, "b" * 32
    assert make_first.hidden_path(first, {"SITE_HIDDEN_PATH": second}) == first
    assert make_first.hidden_path(None, {"SITE_HIDDEN_PATH": second}) == second
    one, two = make_first.hidden_path(None, {}), make_first.hidden_path(None, {"SITE_HIDDEN_PATH": ""})
    assert re.fullmatch(r"[0-9a-f]{32}", one) and re.fullmatch(r"[0-9a-f]{32}", two) and one != two


@pytest.mark.parametrize("bad", ["short", "G" * 32, "a" * 31 + "/", "../" + "a" * 29])
def test_a_bad_hidden_path_is_refused_and_never_shown(bad):
    import make_first
    for flag, env in ((bad, {}), (None, {"SITE_HIDDEN_PATH": bad})):
        with pytest.raises(make_first.Refused) as stop:
            make_first.hidden_path(flag, env)
        assert bad not in str(stop.value)


def test_the_hidden_path_of_the_environment_is_the_address_of_a_build(world, tmp_path):
    path, other = "0123456789abcdef" * 2, "fedcba9876543210" * 2
    done, out = build(world, tmp_path / "env", env=tool_env(SITE_HIDDEN_PATH=path))
    assert done.returncode == 0, done.stdout + done.stderr
    assert seals(out)["hidden"] == path and (out / "HIDDEN" / path / "index.html").is_file()
    done, out = build(world, tmp_path / "flag", env=tool_env(SITE_HIDDEN_PATH=path), extra=("--hidden-path", other))
    assert done.returncode == 0 and seals(out)["hidden"] == other
    done, out = build(world, tmp_path / "bad", env=tool_env(SITE_HIDDEN_PATH="not-a-path"), raqm=False)
    assert done.returncode == 2 and "refused" in done.stdout and "not-a-path" not in done.stdout + done.stderr and not out.exists()


def test_a_build_without_the_words_file_is_refused_with_exit_2(world, tmp_path):
    for number, env in enumerate((tool_env(PRIVATE_WORDS_FILE=None), tool_env(PRIVATE_WORDS_FILE=""), tool_env(PRIVATE_WORDS_FILE=str(tmp_path / "gone.txt")))):
        done, out = build(world, tmp_path / str(number), env=env, raqm=False)
        assert done.returncode == 2 and "PRIVATE_WORDS_FILE" in done.stdout and not out.exists(), done.stdout + done.stderr
        assert len(done.stdout.splitlines()) == 1
    empty = tmp_path / "empty.txt"
    empty.write_text("# only a note\n\n")
    done, out = build(world, tmp_path / "empty", env=tool_env(PRIVATE_WORDS_FILE=str(empty)), raqm=False)
    assert done.returncode == 2 and "no word" in done.stdout and not out.exists()


def test_the_words_come_from_the_file_named_by_the_environment(tmp_path):
    import make_first
    path = tmp_path / "words.txt"
    path.write_text("# a note\nOne-Word\n\nsecond\n")
    assert make_first.private_words({"PRIVATE_WORDS_FILE": str(path)}) == ["one-word", "second"]
    with pytest.raises(make_first.Refused, match="PRIVATE_WORDS_FILE"):
        make_first.private_words({})


def test_the_letters_message_names_the_library_and_both_ways(monkeypatch, tmp_path):
    import make_first
    from src.sound import drawn
    monkeypatch.setattr(drawn, "can_shape", lambda: False)
    with pytest.raises(make_first.Refused) as stop:
        make_first.draw(b"", {}, tmp_path / "folder")
    text = str(stop.value)
    assert "libraqm" in text and "DYLD_LIBRARY_PATH=/opt/homebrew/lib" in text and "libraqm0" in text and "apt" in text


def test_apache_defaults_per_system_and_the_environment_wins():
    import local_server
    assert local_server.apache_paths({}, "Darwin") == ("/usr/sbin/httpd", "/usr/libexec/apache2")
    assert local_server.apache_paths({}, "Linux") == ("/usr/sbin/apache2", "/usr/lib/apache2/modules")
    assert local_server.apache_paths({"APACHE_BIN": "/opt/x/httpd"}, "Linux") == ("/opt/x/httpd", "/usr/lib/apache2/modules")
    assert local_server.apache_paths({"APACHE_BIN": "/opt/x/httpd", "APACHE_MODULES": "/opt/x/mods"}, "Darwin") == ("/opt/x/httpd", "/opt/x/mods")
    assert local_server.apache_paths({"APACHE_MODULES": "/opt/x/mods"}, "Linux") == ("/usr/sbin/apache2", "/opt/x/mods")


def test_the_module_list_is_kept_and_only_modules_that_exist_are_loaded(tmp_path):
    import local_server
    assert list(local_server.NEEDED) == ["mpm_prefork_module", "unixd_module", "authz_core_module", "dir_module", "mime_module", "headers_module",
                                         "rewrite_module", "alias_module", "setenvif_module", "autoindex_module"]
    (tmp_path / "mod_dir.so").write_text("")
    (tmp_path / "mod_mime.so").write_text("")
    lines = local_server.module_lines(str(tmp_path)).splitlines()
    assert lines == [f"LoadModule dir_module {tmp_path}/mod_dir.so", f"LoadModule mime_module {tmp_path}/mod_mime.so"]


def test_the_mime_types_file_is_the_one_that_exists(tmp_path):
    import local_server
    there = tmp_path / "mime.types"
    there.write_text("")
    assert local_server.types_line([str(tmp_path / "no"), str(there)]) == f'TypesConfig "{there}"'
    assert local_server.types_line([str(tmp_path / "no")]) == ""


def test_brotli_is_taken_from_the_path_first(tmp_path, monkeypatch):
    import check_live
    first, second = tmp_path / "one", tmp_path / "two"
    for folder in (first, second):
        folder.mkdir()
        (folder / "brotli").write_text("#!/bin/sh\n")
        (folder / "brotli").chmod(0o755)
    assert check_live.find_brotli(str(first), (str(second),)) == str(first / "brotli")
    assert check_live.find_brotli(str(tmp_path / "empty"), (str(second),)) == str(second / "brotli")
    assert check_live.find_brotli(str(tmp_path / "empty"), ()) is None


def check_lines(lines):
    return {line.split()[1].rstrip(":"): line for line in lines}


def test_doctor_names_each_missing_setting_and_exits_2(tmp_path):
    import make_first
    lines, code = make_first.doctor({"PATH": "", "APACHE_BIN": "/nonexistent"}, ROOT, public=True, brotli_fallback=())
    found = check_lines(lines)
    assert code == 2 and all(line.startswith(("OK", "FIX")) for line in lines)
    assert found["SITE_HIDDEN_PATH"].startswith("FIX") and found["PRIVATE_WORDS_FILE"].startswith("FIX") and found["apache"].startswith("FIX") and found["brotli"].startswith("FIX")
    lines, code = make_first.doctor({"PATH": "", "SITE_HIDDEN_PATH": "x" * 32, "PRIVATE_WORDS_FILE": str(tmp_path / "gone")}, ROOT, public=True)
    assert check_lines(lines)["SITE_HIDDEN_PATH"].startswith("FIX") and check_lines(lines)["PRIVATE_WORDS_FILE"].startswith("FIX") and code == 2


def test_doctor_passes_the_settings_that_are_right(tmp_path):
    import make_first
    environ = {"PATH": "", "SITE_HIDDEN_PATH": "0123456789abcdef" * 2, "PRIVATE_WORDS_FILE": str(WORDS), "APACHE_BIN": "/nonexistent"}
    lines, _ = make_first.doctor(environ, ROOT, public=True)
    found = check_lines(lines)
    assert found["SITE_HIDDEN_PATH"].startswith("OK") and found["PRIVATE_WORDS_FILE"].startswith("OK")
    assert "0123456789abcdef" not in "".join(lines)
    assert found["apache"].startswith("FIX") and "APACHE_BIN" in found["apache"]
    lines, _ = make_first.doctor({"PATH": ""}, ROOT, public=False)
    assert "SITE_HIDDEN_PATH" not in check_lines(lines)


def test_doctor_says_when_the_letters_or_the_fonts_are_missing(monkeypatch, tmp_path):
    import make_first
    from src.sound import drawn
    shaping = raqm_ready()
    monkeypatch.setattr(drawn, "can_shape", lambda: False)
    found = check_lines(make_first.doctor({}, ROOT, public=False)[0])
    assert found["raqm"].startswith("FIX") and "libraqm" in found["raqm"]
    found = check_lines(make_first.doctor({}, ROOT, public=False, fonts_dir=tmp_path)[0])
    assert found["fonts"].startswith("FIX") and "assets/fonts" in found["fonts"]
    if shaping is False:
        return
    monkeypatch.undo()
    assert check_lines(make_first.doctor({}, ROOT, public=False)[0])["fonts"].startswith("OK")


def test_doctor_says_when_a_whole_font_that_the_stylesheet_names_is_missing(tmp_path):
    import make_first
    fonts = ROOT / "src" / "sound" / "assets" / "fonts"
    for path in fonts.glob("*.woff2"):
        shutil.copyfile(path, tmp_path / path.name)
    assert check_lines(make_first.doctor({}, ROOT, public=False, fonts_dir=tmp_path)[0])["fonts"].startswith("OK")
    (tmp_path / "corm-all.woff2").unlink()
    found = check_lines(make_first.doctor({}, ROOT, public=False, fonts_dir=tmp_path)[0])
    assert found["fonts"].startswith("FIX") and "corm-all.woff2" in found["fonts"]


def test_doctor_from_the_command_line():
    done = raw(str(HERE / "make_first.py"), "doctor", "--public", env=tool_env(PRIVATE_WORDS_FILE=None, APACHE_BIN="/nonexistent", PATH=os.defpath))
    assert done.returncode == 2 and "FIX SITE_HIDDEN_PATH" in done.stdout and "FIX PRIVATE_WORDS_FILE" in done.stdout and "FIX apache" in done.stdout, done.stdout + done.stderr
    assert all(line.startswith(("OK", "FIX")) for line in done.stdout.splitlines()[:-1]) and done.stdout.splitlines()[-1] == "[make_first] refused=2"


def test_nothing_private_or_mac_only_is_in_the_tools():
    names = [path for path in HERE.iterdir() if path.suffix in {".py", ".md"}]
    assert len(names) >= 7
    for path in names:
        text = path.read_text("utf-8")
        assert "/Us" + "ers/" not in text, path.name
        assert not re.search(r"\b[0-9a-f]{32}\b", text), path.name
        assert not re.search(r"\bsed -i|subprocess[^\n]*\[\"open\"", text), path.name
    assert not (HERE / "private-words.txt").exists()


def raw(*command, env=None):
    tool_run.strip = False
    try:
        return tool_run([sys.executable, *command], capture_output=True, text=True, env=env or PLAIN)
    finally:
        tool_run.strip = True


def test_every_tool_ends_with_one_status_line(tmp_path):
    ok = raw(str(HERE / "make_first.py"), "doctor", env=tool_env(PATH=os.environ["PATH"]))
    assert ok.stdout.splitlines()[-1] == ("[make_first] ok" if ok.returncode == 0 else "[make_first] refused=2"), ok.stdout
    refused = raw(str(HERE / "make_first.py"), "touch", str(tmp_path))
    assert refused.returncode == 2 and refused.stdout.splitlines()[-1] == "[make_first] refused=2 code=other" and refused.stdout.count("[make_first]") == 1
    gone = raw(str(HERE / "make_first.py"), "doctor", "--public", env=tool_env(PRIVATE_WORDS_FILE=None))
    assert gone.returncode == 2 and gone.stdout.splitlines()[-1] == "[make_first] refused=2"
    for tool, words in (("make_half.py", ["2026-12-17", "--photo", str(tmp_path / "none"), "--src", "invented", "--out", str(tmp_path / "h.json"), "--branch", "HEAD"]),
                        ("check_live.py", [str(tmp_path), "PAGE"]), ("visitors.py", [str(tmp_path), "PAGE"])):
        done = raw(str(HERE / tool), *words)
        last = done.stdout.splitlines()[-1] if done.stdout else ""
        assert STATUS.fullmatch(last) and last.startswith(f"[{tool[:-3]}]") and last.endswith(f"refused={done.returncode}"), (tool, done.stdout, done.stderr[-300:])
    odd = raw(str(HERE / "make_first.py"), "no-such-task")
    assert odd.returncode == 2 and odd.stdout.splitlines()[-1] == "[make_first] refused=2"


def test_doctor_public_reads_the_environment_and_the_flag_wins(tmp_path):
    good, other = "0123456789abcdef" * 2, "fedcba9876543210" * 2
    env = {"PATH": "", "SITE_HIDDEN_PATH": "wrong", "PRIVATE_WORDS_FILE": str(WORDS)}
    import make_first
    assert check_lines(make_first.doctor(env, ROOT, public=True)[0])["SITE_HIDDEN_PATH"].startswith("FIX")
    found = check_lines(make_first.doctor(env, ROOT, public=True, hidden_flag=good)[0])
    assert found["SITE_HIDDEN_PATH"].startswith("OK") and found["PRIVATE_WORDS_FILE"].startswith("OK")
    assert check_lines(make_first.doctor({**env, "SITE_HIDDEN_PATH": good}, ROOT, public=True, hidden_flag="wrong")[0])["SITE_HIDDEN_PATH"].startswith("FIX")
    assert "SITE_HIDDEN_PATH" not in check_lines(make_first.doctor({"PATH": ""}, ROOT, public=False, hidden_flag=good)[0])
    # Through the command line: the environment alone, then the flag over a wrong environment.
    from_env = raw(str(HERE / "make_first.py"), "doctor", "--public", env=tool_env(SITE_HIDDEN_PATH=good))
    assert "OK SITE_HIDDEN_PATH" in from_env.stdout and "OK PRIVATE_WORDS_FILE" in from_env.stdout and good not in from_env.stdout
    flagged = raw(str(HERE / "make_first.py"), "doctor", "--public", "--hidden-path", other, env=tool_env(SITE_HIDDEN_PATH="wrong"))
    assert "OK SITE_HIDDEN_PATH" in flagged.stdout and other not in flagged.stdout
    unreadable = raw(str(HERE / "make_first.py"), "doctor", "--public", env=tool_env(SITE_HIDDEN_PATH=good, PRIVATE_WORDS_FILE=str(tmp_path / "gone")))
    assert unreadable.returncode == 2 and "FIX PRIVATE_WORDS_FILE" in unreadable.stdout


SECRET = "0f1e2d3c4b5a6978" + "8796a5b4c3d2e1f0"  # invented


def nowhere(done, label):
    assert SECRET not in done.stdout + done.stderr, label


def test_the_hidden_address_is_never_printed(world, tmp_path):
    env = tool_env(SITE_HIDDEN_PATH=SECRET)
    done, out = build(world, tmp_path / "b", env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    nowhere(done, "build")
    assert "hidden address: set (not shown)" in done.stdout.splitlines()
    assert seals(out)["hidden"] == SECRET
    make = str(HERE / "make_first.py")
    for words, label in (((make, "touch", str(out / "HIDDEN")), "touch"), ((make, "doctor", "--public"), "doctor"),
                         ((make, "doctor", "--public", "--hidden-path", SECRET), "doctor flag"),
                         ((make, "verify", str(out), "HIDDEN", seals(out)["seals"]["HIDDEN"]), "verify")):
        nowhere(raw(*words, env=env), label)
    extra = out / "HIDDEN" / SECRET / "extra.txt"
    extra.write_text("x")
    wrong = raw(make, "verify", str(out), "HIDDEN", seals(out)["seals"]["HIDDEN"], env=env)
    assert wrong.returncode == 2 and "unknown file" in wrong.stdout
    nowhere(wrong, "verify of a folder with an unknown file")
    extra.unlink()
    # A refusal that is given the address by the flag does not repeat it.
    refused = raw(make, "build", DAY, "--repo", str(world["root"]), "--branch", "main", "--main", "main", "--no-music", "--keep-hidden", "--hidden-path", SECRET,
                  "--out", str(tmp_path / "r"), env=env)
    assert refused.returncode == 2
    nowhere(refused, "refused build")
    half = raw(str(HERE / "make_half.py"), "2026-12-17", "--photo", str(tmp_path / "none"), "--src", "invented", "--out", str(tmp_path / "h.json"), env=env)
    nowhere(half, "make_half")


def test_the_hidden_address_stays_out_of_check_live_and_local_server(world, tmp_path):
    from local_server import StandIn
    Apache = apache_class()
    env = tool_env(SITE_HIDDEN_PATH=SECRET)
    done, out = build(world, tmp_path / "b", env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    others, site = StandIn(0), Apache(out / "HIDDEN", free_port())
    try:
        words = (str(HERE / "check_live.py"), str(out), "HIDDEN", "--local", site.base, "--stand-in", others.base, "--pace", "0")
        good = raw(*words, env=env)
        assert good.returncode == 0, good.stdout
        nowhere(good, "check_live ok")
        (site.root / SECRET / "index.html").write_text("changed")
        bad = raw(*words, env=env)
        assert bad.returncode == 1
        nowhere(bad, "check_live fault")
        (site.root / SECRET / "index.html").unlink()
        gone = raw(*words, env=env)
        assert gone.returncode != 0
        nowhere(gone, "check_live with a lost file")
    finally:
        site.stop()
        others.stop()
    server = subprocess.Popen([sys.executable, str(HERE / "local_server.py"), str(out / "HIDDEN"), str(free_port()), "0"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        first = server.stdout.readline()
        assert first.startswith("site http://127.0.0.1:")
        assert SECRET not in first
    finally:
        server.terminate()
        said = server.communicate(timeout=20)
    assert SECRET not in said[0] + said[1]


def test_the_workflow_proves_the_tools_on_ubuntu():
    text = (ROOT / ".github/workflows/launch_tools.yml").read_text("utf-8")
    before_push, push = text.split("\n  push:\n")
    pull_request = before_push.split("\n  pull_request:\n")[1]
    push = push.split("\npermissions:")[0]
    wanted = ["tools/launch/**", "src/sound/**", "assets/**", "requirements.txt", "requirements-ci.lock", "tests/test_launch_tools.py",
              "tests/test_player_browser/**", "tests/test_phone_browser/**", "tests/test_moves_browser/**", "tests/test_whole_fold_browser/**", "tests/test_drawn_browser/**",
              "tests/test_slow_line_browser/**",
              "tests/test_drawn_give_up_browser/**", "tests/test_both_ways_browser/**",
              "tests/test_fonts_browser/**",
              ".github/workflows/launch_tools.yml"]
    assert re.findall(r'      - "([^"]+)"', pull_request) == wanted and "branches" not in pull_request
    assert re.findall(r'      - "([^"]+)"', push) == wanted and re.match(r"    branches:\n      - main\n    paths:\n", push)
    for needed in ("tools/launch/**", "tests/test_launch_tools.py", "pull_request:", "push:", "ubuntu-24.04", '"3.11"', "apache2 brotli libraqm0 libfribidi0 libharfbuzz0b",
                   "systemctl stop apache2", "pip install -r requirements.txt", "make_first.py doctor", "pytest tests/test_launch_tools.py", "contents: read",
                   "CHROME: /usr/bin/google-chrome", 'node-version: "22"', "node tests/test_player_browser/check.mjs",
                   "python -m tests.test_drawn_browser.make_site drawn-site", "node tests/test_drawn_browser/p0.mjs drawn-site",
                   "python -m tests.test_both_ways_browser.make_site both-site", "node tests/test_both_ways_browser/check.mjs both-site",
                   "node tests/test_both_ways_browser/check.mjs drawn-site", "node tests/test_both_ways_browser/check.mjs player-site",
                   "python -m tests.test_moves_browser.make_site moves-site", "node tests/test_moves_browser/check.mjs moves-site",
                   "python -m tests.test_whole_fold_browser.make_site fold-site", "node tests/test_whole_fold_browser/check.mjs fold-site",
                   "python -m tests.test_fonts_browser.make_site fonts-site", "node tests/test_fonts_browser/check.mjs fonts-site"):
        assert needed in text, needed
    assert "secrets." not in text and "SOUND_REQUIRE_SHAPING" not in text


def test_the_summary_says_where_the_hidden_address_came_from(world, tmp_path):
    new, _ = build(world, tmp_path / "new")
    assert new.returncode == 0 and "hidden address: new (not from the setting)" in new.stdout.splitlines() and "hidden address: set" not in new.stdout
    kept, _ = build(world, tmp_path / "kept", env=tool_env(SITE_HIDDEN_PATH=SECRET))
    assert kept.returncode == 0 and "hidden address: set (not shown)" in kept.stdout.splitlines() and "hidden address: new" not in kept.stdout


def crash(tmp_path, **env):
    script = f"import sys; sys.path.insert(0, {str(HERE)!r}); import folders\ndef main():\n    raise KeyError('{SECRET} a private word')\nraise SystemExit(folders.run_tool('make_first', main))"
    return subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env={**PLAIN, **env})


def test_a_crash_is_not_a_refusal(tmp_path):
    done = crash(tmp_path)
    assert done.returncode == 3 and done.stdout.splitlines()[-1] == "[make_first] failed=1 error=KeyError", done.stdout + done.stderr
    assert "private word" not in done.stdout + done.stderr and SECRET not in done.stdout + done.stderr and "Traceback" not in done.stdout + done.stderr


def test_launch_debug_shows_the_traceback_on_stderr_only(tmp_path):
    done = crash(tmp_path, LAUNCH_DEBUG="1")
    assert done.returncode == 3 and "Traceback" in done.stderr and "Traceback" not in done.stdout
    assert SECRET not in done.stdout + done.stderr and done.stdout.splitlines()[-1] == "[make_first] failed=1 error=KeyError"


def test_a_words_file_that_cannot_be_read_as_text_is_a_refusal(tmp_path):
    import make_first
    from folders import Refused
    bad = tmp_path / "words.txt"
    bad.write_bytes(b"\xff\xfe\x00 not text \xc3\x28")
    with pytest.raises(Refused, match="PRIVATE_WORDS_FILE"):
        make_first.private_words({"PRIVATE_WORDS_FILE": str(bad)})


class FakeApache:
    """Stands in for the Apache process: records what it is told and what its conf said."""
    wait_times_out = False
    exited = None
    polls = None
    writes_pid = True

    def __init__(self, args, **kwargs):
        self.pid, self.calls, self.waits = 2_000_000_000, [], 0
        conf = Path(args[args.index("-f") + 1])
        self.conf = conf.read_text("utf-8")
        (conf.parent / "errors").write_text("one\nthe key is " + SECRET + "\ntwo\n")
        if self.writes_pid:
            (conf.parent / "pid").write_text("2000000000\n")
        FakeApache.last = self

    def poll(self):
        if self.polls:
            return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        return self.exited

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")

    def wait(self, timeout=None):
        self.waits += 1
        if self.wait_times_out and timeout is not None:
            raise subprocess.TimeoutExpired("apache", timeout)
        return 0


@pytest.fixture
def fake_apache(monkeypatch, tmp_path):
    import local_server
    monkeypatch.setattr(local_server.subprocess, "Popen", FakeApache)
    monkeypatch.setattr(FakeApache, "wait_times_out", False)
    monkeypatch.setattr(FakeApache, "exited", None)
    monkeypatch.setattr(FakeApache, "polls", None)
    monkeypatch.setattr(FakeApache, "writes_pid", True)
    groups = []
    monkeypatch.setattr(local_server.os, "killpg", lambda pid, sig: groups.append((pid, sig)))
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x")
    return local_server, site, groups


def test_local_server_conf_keeps_its_runtime_files_in_the_work_folder(fake_apache):
    import local_server
    _, site, _ = fake_apache
    from local_server import StandIn
    others = StandIn(0)
    try:
        server = local_server.Apache(site, others.server.server_port)
    finally:
        others.stop()
    conf = FakeApache.last.conf
    assert f'DefaultRuntimeDir "{server.work}"' in conf and f'PidFile "{server.work}/pid"' in conf
    server.stop()


def test_a_stale_server_on_the_port_does_not_count_as_ready(fake_apache, monkeypatch):
    import local_server
    from folders import Refused
    _, site, _ = fake_apache
    monkeypatch.setattr(FakeApache, "exited", 1)
    others = local_server.StandIn(0)
    try:
        with pytest.raises(Refused) as caught:
            local_server.Apache(site, others.server.server_port)
    finally:
        others.stop()
    said = str(caught.value)
    assert "Apache does not start" in said and "two" in said and SECRET not in said and "(hidden)" in said


def test_a_server_that_will_not_stop_is_killed_and_its_group_ends(fake_apache, monkeypatch):
    import local_server
    _, site, groups = fake_apache
    monkeypatch.setattr(FakeApache, "wait_times_out", True)
    others = local_server.StandIn(0)
    try:
        server = local_server.Apache(site, others.server.server_port)
        process = FakeApache.last
        server.stop()
        server.stop()
    finally:
        others.stop()
    assert "kill" in process.calls and process.waits == 2
    assert (process.pid, local_server.signal.SIGTERM) in groups and (process.pid, local_server.signal.SIGKILL) in groups
    assert not server.work.exists()


def test_the_server_stops_at_exit_too(fake_apache, monkeypatch):
    import local_server
    _, site, _ = fake_apache
    registered = []
    monkeypatch.setattr(local_server.atexit, "register", lambda function, *args: registered.append(function))
    others = local_server.StandIn(0)
    try:
        server = local_server.Apache(site, others.server.server_port)
    finally:
        others.stop()
    assert server.stop in registered
    server.stop()


def test_local_server_ends_with_a_status_line(tmp_path):
    none = subprocess.run([sys.executable, str(HERE / "local_server.py")], capture_output=True, text=True, env=PLAIN)
    assert none.returncode == 2 and none.stdout.splitlines()[-1] == "[local_server] refused=2", none.stdout + none.stderr
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x")
    env = {**PLAIN, "APACHE_BIN": "/usr/bin/false", "APACHE_MODULES": str(tmp_path)}
    broken = subprocess.run([sys.executable, str(HERE / "local_server.py"), str(site), str(free_port()), "0"], capture_output=True, text=True, env=env, timeout=60)
    assert broken.returncode == 2 and broken.stdout.splitlines()[-1] == "[local_server] refused=2" and "Apache does not start" in broken.stdout, broken.stdout + broken.stderr


def test_a_server_that_dies_just_after_an_answer_is_not_ready(fake_apache, monkeypatch):
    """Something else answered on the port, and our Apache was gone by then."""
    import local_server
    from folders import Refused
    _, site, _ = fake_apache
    monkeypatch.setattr(FakeApache, "polls", [None, 1])
    others = local_server.StandIn(0)
    try:
        with pytest.raises(Refused, match="Apache does not start"):
            local_server.Apache(site, others.server.server_port)
    finally:
        others.stop()


def test_the_server_is_not_ready_before_its_pid_file_is_there(fake_apache, monkeypatch):
    import local_server
    from folders import Refused
    _, site, _ = fake_apache
    monkeypatch.setattr(FakeApache, "writes_pid", False)
    others = local_server.StandIn(0)
    try:
        with pytest.raises(Refused, match="Apache does not start"):
            local_server.Apache(site, others.server.server_port)
    finally:
        others.stop()


def test_a_missing_apache_binary_leaves_no_work_folder(tmp_path, monkeypatch):
    import local_server
    from folders import Refused
    made = []
    real = tempfile.mkdtemp
    monkeypatch.setattr(local_server.tempfile, "mkdtemp", lambda *args, **kwargs: made.append(real(*args, **kwargs)) or made[-1])
    monkeypatch.setenv("APACHE_BIN", str(tmp_path / "no-such-httpd"))
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x")
    with pytest.raises(Refused, match="Apache does not start"):
        local_server.Apache(site, free_port())
    assert len(made) == 1 and not Path(made[0]).exists()


def test_the_stop_signals_are_taken_before_apache_is_built(tmp_path, monkeypatch):
    import signal
    import local_server
    seen = {}

    class Early:
        def __init__(self, folder, port):
            seen.update({number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)})
            raise KeyboardInterrupt

    site = tmp_path / "site"
    site.mkdir()
    old = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    monkeypatch.setattr(local_server, "Apache", Early)
    monkeypatch.setattr(sys, "argv", ["local_server.py", str(site), "0", "0"])
    try:
        assert local_server.main() == 0
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)
    assert seen[signal.SIGTERM] not in (signal.SIG_DFL, old[signal.SIGTERM]) and seen[signal.SIGINT] not in (signal.SIG_DFL, signal.default_int_handler)


def test_a_live_build_that_fails_a_later_check_leaves_no_facts_file(world, tmp_path):
    require_raqm()
    facts = tmp_path / "FACTS.json"
    (tmp_path / "trial.json").write_text(json.dumps([ROW]))
    (tmp_path / "half.json").write_text(json.dumps(world["half"]))
    script = f"""import sys
sys.path[:0] = [{str(HERE)!r}, {str(world["root"])!r}]
import make_first, folders
from src.sound import jamendo
live = {{"id": "1000001", "title": "The Door Left Open", "maker_id": "77", "seconds": 223, "licence_url": "https://creativecommons.org/licenses/by/3.0/", "maker": "Sample Ensemble",
        "url": "https://www.jamendo.com/track/1000001", "stream_url": {JAMENDO!r}, "tags": set(), "lang": "", "gender": "", "vocalinstrumental": "instrumental",
        "lyrics": False, "facts": {{}}, "loudness": [50] * 120}}
class Fake:
    live_track = lambda self, number: print("asked jamendo") or live
    stream_ok = lambda self, number: True
jamendo.client_from_environment = Fake
def later(*words):
    raise folders.Refused("a later check fails")
make_first.check_texts = later
raise SystemExit(folders.run_tool("make_first", make_first.main))"""
    words = ["build", DAY, "--repo", str(world["root"]), "--branch", "main", "--main", "main", "--track", str(tmp_path / "trial.json"), "--facts", str(facts),
             "--half", str(tmp_path / "half.json"), "--out", str(tmp_path / "out"), "--live"]
    done = subprocess.run([sys.executable, "-c", script, *words], capture_output=True, text=True, env={**PLAIN, "JAMENDO_CLIENT_ID": "invented"})
    assert done.returncode == 2 and "asked jamendo" in done.stdout and "a later check fails" in done.stdout, done.stdout + done.stderr[-600:]
    assert not facts.exists() and not (tmp_path / "out").exists()


# listen: the night's music record to the two files that build takes


class Records:
    """The private store as listen reads it: a record by its id, and the take-downs with their count, as withdrawn.checked asks."""

    def __init__(self, records, taken=(), counted=True):
        self.records = dict(records) | {each["run_id"]: each for each in taken}
        if counted:
            self.records["withdrawn_count"] = {"run_id": "withdrawn_count", "kind": "take_down_count", "count": len(taken), "ids": sorted(each["run_id"] for each in taken),
                                               "at": "2026-12-19T00:00:00+00:00"}

    def load_run_record(self, name):
        return self.records.get(name)

    def load_run_records(self, **_):
        return [each for each in self.records.values() if "run_id" in each]


class Parts:
    """The part of the store with the nights' candidates."""

    def __init__(self, held=()):
        self.held = dict(held)

    def get(self, key):
        return self.held.get(key)


CHOSEN = {"run_id": f"soundtrack_measured_replay:{DAY}", "kind": "soundtrack_measured_replay", "date": DAY, "reason": "chosen",
          "title": "The Door Left Open", "track_id": "1000001", "maker_id": "77", "seconds": 412.5, "picked_by": "panel-gemini", "picked_track_id": "1000001",
          "checked_ok": ["2000002", "1000001"], "search_lines": {"1": "Somebody is still awake and hopes for a knock."}}
AGAIN_ROW = {**CHOSEN, "run_id": f"soundtrack_measured_replay:again1:{DAY}", "again": 1, "track_id": "2000002", "title": "Another Door"}
# The measured choice took another track than the panel: its title and maker stand in the night's own part of the candidates.
OTHER_FIRST = {**CHOSEN, "track_id": "2000002", "title": "Another Door", "maker_id": "88"}
PART = {"rows": [{"n": 1, "title": "Another Door", "track": "2000002", "maker": "88"}, {"n": 2, "title": "The Door Left Open", "track": "1000001", "maker": "77"}]}


def run_listen(world, tmp_path, monkeypatch, capsys, records, fetch=None, parts=(), **store):
    """make_first's listen entry with a fake store and a fake Jamendo; the exit code, the printed lines, the out folder, the asks."""
    import make_first
    monkeypatch.setenv("JAMENDO_CLIENT_ID", "invented-client")
    asked = []

    def ask(row, day, word, taken_down):
        asked.append((dict(row), day, word, taken_down))
        return fetch(row, day, word) if fetch else facts_of(world["night"])
    monkeypatch.setattr(make_first, "ask_jamendo", ask)
    out = tmp_path / "listen-out"
    code = make_first.listen_main([DAY, "--out", str(out), "--repo", str(world["root"]), "--main", "main"], store_of=lambda: (Records(records, **store), Parts({key: json.dumps(value) for key, value in dict(parts).items()})))
    lines = capsys.readouterr().out.splitlines()
    return code, lines, out, asked


def test_listen_without_the_music_record_waits(world, tmp_path, monkeypatch, capsys):
    """No record of the night (an again-record alone is not the night's) is exit 3 and the line that says so; nothing is written."""
    for records in ({}, {AGAIN_ROW["run_id"]: AGAIN_ROW}):
        code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, records)
        assert (code, lines[-1]) == (3, "waiting: no music record") and not out.exists() and not asked, lines


@pytest.mark.parametrize("record, said", [
    ({"date": DAY, "reason": "none_fits", "seconds": 300.0}, "quiet: none_fits"),
    ({"date": DAY, "reason": "chosen", "title": "The Door Left Open", "seconds": 300.0}, "quiet: no track"),
    ({"date": DAY, "reason": "chosen", "track_id": "1000001", "seconds": 300.0}, "quiet: no track"),
    ({"date": DAY, "reason": "Somebody is still awake and hopes for a knock.", "seconds": 300.0}, "quiet: other"),
    ({"date": DAY, "reason": "source_withdrawn"}, "quiet: source_withdrawn"),
])
def test_listen_without_a_chosen_piece_is_quiet(world, tmp_path, monkeypatch, capsys, record, said):
    """A record that ended without a piece is exit 0 and a last line that starts with quiet; no text of the store is printed."""
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: record})
    assert code == 0 and lines[-1].startswith("quiet") and lines[-1] == said and not out.exists() and not asked, lines


@pytest.mark.parametrize("record", [
    {"date": DAY, "reason": "started", "held_usd": []},
    {key: value for key, value in CHOSEN.items() if key != "seconds"},
    {"date": DAY, "reason": "none_fits"},
    {"date": DAY, "reason": "chosen", "seconds": None, "track_id": "1000001", "title": "The Door Left Open"},
    {"date": DAY, "reason": "no_new_edition"},
    {"date": DAY, "reason": "archive_missing"},
])
def test_listen_waits_while_the_music_record_is_not_final(world, tmp_path, monkeypatch, capsys, record):
    """The record is saved many times while the choice goes on, "chosen" before the last save: only the last save writes "seconds",
    and only a withdrawn source ends without it (a night that holds nothing may run again under the same key). Anything else is exit 3 "waiting: music not final"; nothing is asked or written."""
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: record})
    assert (code, lines[-1]) == (3, "waiting: music not final") and not out.exists() and not asked, lines


KNOWN = {"bytes": 8_000_000, "sha256": "a" * 64}


@pytest.mark.parametrize("known, now, said", [
    ({"track_id": "1000001", **KNOWN}, KNOWN, "the same recording"),
    ({"track_id": "1000001", **KNOWN}, {**KNOWN, "sha256": "b" * 64}, "another recording"),
    ({"track_id": "1000001", **KNOWN}, {**KNOWN, "bytes": 7_999_999}, "another recording"),
    ({"track_id": "1000001", **KNOWN}, None, "recording not compared"),
    ({"track_id": "2000002", **KNOWN}, {**KNOWN, "bytes": 1}, "recording not compared"),
    (None, {**KNOWN, "bytes": 1}, "recording not compared"),
], ids=["the same", "another sound", "another length", "not readable now", "known for another piece", "a night from before"])
def test_listen_says_whether_the_recording_is_the_one_that_was_chosen_and_keeps_the_music(world, tmp_path, monkeypatch, capsys, known, now, said):
    import make_first
    monkeypatch.setattr(make_first, "recording_now", functools.partial(make_first.recording_now, print_of=lambda address: now))
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: {**CHOSEN, "recording_print": known}})
    assert (code, lines[-1]) == (0, f"music: 1000001, {said}") and (out / "TRIAL.json").exists(), lines


def test_listen_waits_for_the_panel(world, tmp_path, monkeypatch, capsys):
    """A final record from before its panel ran is not a pick yet."""
    record = {key: value for key, value in CHOSEN.items() if key not in ("picked_by", "picked_track_id", "checked_ok")}
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: record})
    assert (code, lines[-1]) == (3, "waiting: no panel") and not out.exists() and not asked, lines


@pytest.mark.parametrize("fields, said", [
    ({"picked_by": "none:all_barred", "picked_track_id": None}, "quiet: panel all_barred"),
    ({"picked_by": "none:none_fits"}, "quiet: panel none_fits"),
    ({"picked_by": "none:taken_down", "picked_track_id": None}, "quiet: panel taken_down"),
    ({"picked_by": "m11:panel_error", "picked_track_id": None, "checked_ok": []}, "quiet: panel panel_error and an unchecked pick"),
    ({"picked_by": "m11:guard_refused", "picked_track_id": None, "checked_ok": ["2000002"]}, "quiet: panel guard_refused and an unchecked pick"),
    ({"picked_track_id": "3000003"}, "quiet: panel pick unchecked"),
    ({"picked_track_id": None}, "quiet: panel pick unchecked"),
    ({"picked_by": "Somebody is still awake"}, "quiet: panel other"),
    ({"picked_by": "none:Somebody is still awake"}, "quiet: panel other"),
])
def test_listen_without_a_checked_pick_is_quiet(world, tmp_path, monkeypatch, capsys, fields, said):
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: {**CHOSEN, **fields}})
    assert (code, lines[-1]) == (0, said) and not out.exists() and not asked, lines


@pytest.mark.parametrize("by", ["m11:too_few_readers", "m11:guard_refused", "m11:fewer_than_two_checked", "m11:no_client"])
def test_where_the_panel_could_not_decide_the_measured_pick_that_passed_its_checks_stands(world, tmp_path, monkeypatch, capsys, by):
    record = {**CHOSEN, "picked_by": by, "picked_track_id": None}
    code, lines, _, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: record})
    assert (code, lines[-1]) == (0, "music: 1000001, recording not compared") and asked[0][0]["track_id"] == "1000001", lines


def test_the_panels_pick_wins_over_the_measured_one_with_the_title_that_the_choice_saw(world, tmp_path, monkeypatch, capsys):
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: OTHER_FIRST}, parts={CHOSEN["run_id"]: PART})
    assert (code, lines[-1]) == (0, "music: 1000001, recording not compared"), lines
    assert json.loads((out / "TRIAL.json").read_text()) == [{"date": DAY, "reason": "chosen", "track_id": "1000001", "title": "The Door Left Open", "maker_id": "77"}]


def test_a_pick_whose_title_is_nowhere_is_quiet(world, tmp_path, monkeypatch, capsys):
    for parts in ({}, {CHOSEN["run_id"]: {"rows": []}}):
        code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: OTHER_FIRST}, parts=parts)
        assert (code, lines[-1]) == (0, "quiet: no title to compare") and not asked and not out.exists(), lines


def test_a_final_rerun_stands_for_a_night_that_was_killed(world, tmp_path, monkeypatch, capsys):
    killed = {"run_id": CHOSEN["run_id"], "date": DAY, "reason": "started", "held_usd": []}
    key = f"soundtrack_measured_replay:rerun1:{DAY}"
    code, lines, _, _ = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: killed, key: {**OTHER_FIRST, "run_id": key, "rerun": 1}}, parts={key: PART})
    assert (code, lines[-1]) == (0, "music: 1000001, recording not compared"), lines


def test_a_piece_that_was_taken_down_never_goes_out(world, tmp_path, monkeypatch, capsys):
    """Its marks go to the live check, and the facts are held against the list once more; a list that cannot be trusted lets nothing out."""
    entry = {"run_id": "withdrawn:2026-01-01", "kind": "music_withdrawn", "date": "2026-01-01", "track": "https://www.jamendo.com/track/1000001", "maker": "Nobody", "names": "track"}
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: CHOSEN}, taken=[entry])
    assert (code, lines[-1]) == (0, "quiet: taken down") and "1000001" in asked[0][3][0] and not out.exists(), lines
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: CHOSEN}, counted=False)
    assert (code, lines) == (4, ["error: Unsure"]) and not asked and not out.exists()
    unread = {"run_id": "withdrawn:x", "kind": "something_new"}
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: CHOSEN}, taken=[unread])
    assert (code, lines) == (4, ["error: Unsure"]) and not asked and not out.exists()


def test_listen_writes_the_two_files_that_build_takes(world, tmp_path, monkeypatch, capsys):
    """With the panel's pick: TRIAL.json and FACTS.json, which build's own readers accept, from build's own Jamendo ask; never an again-row."""
    import make_first
    code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: CHOSEN, AGAIN_ROW["run_id"]: AGAIN_ROW})
    assert (code, lines[-1]) == (0, "music: 1000001, recording not compared"), lines
    word = json.loads(git(world["root"], "show", "main:data/pulse_feed.json"))["entries"][1]["artwork_title"]
    assert len(asked) == 1 and asked[0][1:3] == (DAY, word) and asked[0][0]["track_id"] == "1000001"
    trial, facts = json.loads((out / "TRIAL.json").read_text()), json.loads((out / "FACTS.json").read_text())
    assert isinstance(trial, list) and len(trial) == 1 and "again" not in trial[0] and trial[0]["reason"] == "chosen"
    assert "search_lines" not in trial[0] and "2000002" not in json.dumps(trial)
    row = make_first.chosen_row(trial, DAY)
    assert (row["track_id"], row["title"], row["maker_id"]) == ("1000001", "The Door Left Open", "77")
    piece, sound = make_first.music_of(facts, row, DAY, word)
    assert facts == facts_of(world["night"]) and piece["url"].endswith("/1000001") and sound["address"] == JAMENDO
    assert not any(text in "\n".join(lines) for text in ("Somebody", "invented-client"))


def test_the_files_listen_writes_make_a_page(world, tmp_path, monkeypatch, capsys):
    """build without --live takes the two files as they are, as the night's job runs it."""
    code, lines, out, _ = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: CHOSEN})
    assert code == 0, lines
    made, folders = build(world, tmp_path / "built", row=json.loads((out / "TRIAL.json").read_text()), facts=json.loads((out / "FACTS.json").read_text()))
    assert made.returncode == 0, made.stdout + made.stderr[-500:]


def test_listen_says_error_and_nothing_else_when_something_breaks(world, tmp_path, monkeypatch, capsys):
    """A fault, a refusal of Jamendo or facts of another track: exit 4 and the one line "error: CODE", with no text of the fault."""
    import make_first

    class Broken:
        def load_run_record(self, name):
            raise RuntimeError("Somebody is still awake and hopes for a knock.")
    code = make_first.listen_main([DAY, "--out", str(tmp_path / "o"), "--repo", str(world["root"]), "--main", "main"], store_of=lambda: (Broken(), Parts()))
    lines = capsys.readouterr().out.splitlines()
    assert code == 4 and lines == ["error: RuntimeError"], lines

    def refuses(row, day, word):
        raise make_first.Refused("the live check refuses the track: Somebody")

    def another(row, day, word):
        facts = facts_of(world["night"])
        return {**facts, "piece": {**facts["piece"], "url": "https://www.jamendo.com/track/2000002"}}
    for fetch in (refuses, another):
        code, lines, out, asked = run_listen(world, tmp_path, monkeypatch, capsys, {CHOSEN["run_id"]: CHOSEN}, fetch=fetch)
        assert code == 4 and lines == ["error: Refused"] and len(asked) == 1 and not (out / "FACTS.json").exists() and not (out / "TRIAL.json").exists(), lines


def test_listen_from_the_command_line_ends_with_its_own_line(tmp_path):
    """Run as the night's job runs it, in tools/launch: no status line of the other tasks after it, and a store that is not the shared one is exit 4."""
    env = {**PLAIN, "STATE_STORE_BACKEND": "memory"}
    done = subprocess.run([sys.executable, "make_first.py", "listen", DAY, "--out", str(tmp_path / "o")], cwd=HERE, env=env, capture_output=True, text=True)
    assert done.returncode == 4 and re.fullmatch(r"error: \w+", done.stdout.strip()), done.stdout + done.stderr[-500:]
    assert len(done.stdout.splitlines()) == 1 and not (tmp_path / "o").exists()
