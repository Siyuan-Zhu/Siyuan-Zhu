"""The picture that the browser's media controls show on a drawn night with music: a square of the night's drawing in its ink state, made when the
site is built (src/sound/artwork.py), at 64, 128, 256 and 512 px, named by its content in the night's folder and in a template of the page that no
browser loads before the first play. Invented strokes only.

1  No facts of the photograph: a square of the sheet's height on the ink-weighted centre, kept out of the page's faded bands where it fits   test_the_fallback_...
2  Facts: the tight square round what must be kept, centred on the focus                                                                       test_with_facts_...
3  Four square webp files in the night's folder, each named by its bytes, the same bytes on every build                                     test_four_files_...
4  The page names all four in a template: the publish job, the live check and the host keep them; the weight of a first visit leaves them out test_the_page_names_...
5  Nights without music, photograph nights: no picture                                                                                       test_no_picture_...
6  A drawing that cannot be painted: the night builds without the picture, and the job is told one word                                      test_a_drawing_that_...
"""
from dataclasses import replace
import hashlib
import re
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from src.sound import artwork
from src.sound.edition import read_night
from src.sound.listen_page import SealedFiles, _Addresses, _weight, build_site, lettering_of
from src.sound.space import BRIGHT, UNSEEN, PhotoFacts
from tests.test_listen_page import night

DATE = "2030-02-03"
SIZES = (64, 128, 256, 512)
NUMBERS = {"x": 400.0, "base": 300.0, "size": 130.0, "width": 500.0, "cap": 90.0, "left": 0.0, "block": 0.0, "bearing": 0.02, "middle": 0.3}
# The publish job's own patterns: what a page names (kept 48 hours after the page stops naming it) and a name that carries the mark of its bytes.
NAMED = re.compile(r'<link\b(?![^>]*\brel="(?:canonical|alternate)")[^>]*?\bhref="([^"]+)"|\b(?:src|data-file|data-ink)="([^"]+)"|\bsrcset="([^"]+)"')
HASHED = re.compile(r"\.[0-9a-f]{10}\.[A-Za-z0-9]+\Z")  # the job's own pattern ends the name the same way


def strokes(lines, wide=2.0, tone=255):
    """A stroke file body in engrave.py's layout (pack_strokes) for polylines in sheet units, each step at most 15 units."""
    heads, dx, dy, tones = [], [], [], []
    for points in lines:
        k = len(points)
        x0, y0 = (round((v + 16) * 32) for v in points[0])
        heads.append((x0, y0, k, 0, 0, 0))
        x, y = x0 / 32 - 16, y0 / 32 - 16
        for px, py in points:
            sx, sy = round((px - x) * 8), round((py - y) * 8)
            dx.append(sx); dy.append(sy); x += sx / 8; y += sy / 8
        tones += [tone] * ((k - 1) * 4 + 1)
    n, m = len(heads), len(dx)
    side = round(wide * 32)
    return (struct.pack("<2I", n, m) + np.array(heads, "<u2").T.tobytes() + np.array(dx, "i1").tobytes() + np.array(dy, "i1").tobytes()
            + bytes([side]) * m + bytes([side]) * m + bytes(m) + bytes(tones))


# Ink far to the right of the sheet: lines from x 900 to 1300, every 12 units from y 200 to 700.
RIGHT = strokes([[(x, y) for x in range(900, 1301, 10)] for y in range(200, 701, 12)])
INK = b"RIFF-invented-ink-picture"


def sealed(body=RIGHT, night=DATE):
    head = b"DRAWN1\0\0" + struct.pack("<4I", 40 + len(body), zlib.crc32(body), len(INK), zlib.crc32(INK)) + night.encode().ljust(16, b"\0")
    return head + body


def drawn(record, body=RIGHT, kind="under", ground="paper"):
    data = sealed(body)
    layout = {"kind": kind, "reason": "invented", "ground": ground, **NUMBERS, "lettering": lettering_of(read_night(record)),
              "sha256": hashlib.sha256(data).hexdigest()}
    return SealedFiles(data, INK, layout)


def painter(body=RIGHT, ground="paper"):
    colours = {"paper": ("#fbf0ea", "#211d1b"), "night": ("#100d0b", "#eef2f6")}[ground]
    return artwork.Painter(sealed(body), *colours, night=ground == "night")


def built(tmp_path, record, given, name="site", **more):
    report = build_site([record], plates_of(tmp_path), tmp_path / name, templates={DATE: given} if given else {}, **more)
    folder = tmp_path / name / DATE
    return report, folder, (folder / "index.html").read_text("utf-8")


def plates_of(tmp_path):
    folder = tmp_path / "plates"
    if not folder.is_dir():
        folder.mkdir()
        for ending in ("", "-dark"):
            (folder / f"{DATE}{ending}.webp").write_bytes(f"{DATE}{ending}.webp".encode())
    return folder


def art_files(folder):
    return sorted((path for path in folder.iterdir() if path.name.startswith("art-")), key=lambda path: int(path.name.split("-")[1].split(".")[0]))


def test_the_fallback_square_is_the_sheet_s_height_on_the_ink_centre_and_keeps_out_of_the_faded_sides():
    # The centre of the ink is near x 1100; the square of 900 would stand at 650, and is kept inside the part the page draws at more than half
    # weight (105 to 1245 across). Down, 900 does not fit inside that part, so the fade is not counted there.
    assert artwork.crop_of(painter(), None, None) == (345, 0, 900)


def test_the_fallback_square_is_the_same_on_a_night_ground():
    assert artwork.crop_of(painter(ground="night"), None, None) == (345, 0, 900)


def test_with_facts_the_square_is_the_tight_one_round_what_must_be_kept_on_the_focus():
    facts = PhotoFacts(focus=(0.5, 0.5), keep=((0.4, 0.4, 0.6, 0.6),))
    # The keep box is 270 x 180 units of the sheet; with 54 on each side the square would be 378, and is never less than 513.
    assert artwork.crop_of(painter(), facts, (1350, 900)) == (418, 194, 513)


def test_with_facts_from_a_taller_photograph_the_boxes_go_through_the_sheet_s_cut_first():
    # A 3:3 photograph is cut to 3:2 in the middle: a sixth falls away at the top and at the bottom.
    facts = PhotoFacts(focus=(0.5, 0.5), keep=((0.1, 1 / 6, 0.9, 5 / 6),))
    x0, y0, side = artwork.crop_of(painter(), facts, (900, 900))
    assert side == 900 and y0 == 0


def test_four_files_square_webp_named_by_their_bytes_in_the_night_s_folder(tmp_path):
    report, folder, html = built(tmp_path, night(), drawn(night()))
    files = art_files(folder)
    assert [path.name.split(".")[0] for path in files] == [f"art-{size}" for size in SIZES]
    for path, size in zip(files, SIZES):
        assert HASHED.search(path.name) and path.name == f"art-{size}.{hashlib.sha256(path.read_bytes()).hexdigest()[:10]}.webp"
        with Image.open(path) as image:
            assert image.format == "WEBP" and image.size == (size, size)
    assert report.pictures[DATE]["template"] == "drawing.bin"


def test_what_moves_in_the_photograph_does_not_say_where_to_cut(tmp_path):
    record = night()
    plain, moving, looked = (
        [path.name for path in art_files(built(tmp_path, record, drawn(record), name, facts={DATE: facts} if facts else {})[1])]
        for name, facts in (("plain", None), ("moving", replace(UNSEEN, moves=BRIGHT, lift=0.3)), ("looked", PhotoFacts(keep=((0.4, 0.4, 0.6, 0.6),)))))
    assert moving == plain != looked


def test_the_picture_is_painted_on_the_page_s_ground_with_the_page_s_ink(tmp_path):
    record = night()
    _, folder, _ = built(tmp_path, record, drawn(record))
    with Image.open(art_files(folder)[-1]) as image:
        pixels = np.asarray(image.convert("RGB"), float)
    ground = np.array([int(record["colours"]["light"]["bg"][i:i + 2], 16) for i in (1, 3, 5)], float)
    # Most of the square is ground; the strokes are darker than it.
    corner = pixels[:8, :8].reshape(-1, 3).mean(0)
    assert np.abs(corner - ground).max() < 6
    assert pixels.mean() < ground.mean()


def test_the_same_drawing_gives_the_same_bytes_on_every_build(tmp_path):
    _, first, _ = built(tmp_path, night(), drawn(night()), "one")
    _, second, _ = built(tmp_path, night(), drawn(night()), "two")
    assert [path.read_bytes() for path in art_files(first)] == [path.read_bytes() for path in art_files(second)]


def test_the_page_names_all_four_in_a_template_that_no_browser_loads(tmp_path):
    _, folder, html = built(tmp_path, night(), drawn(night()))
    names = [f"/{DATE}/{path.name}" for path in art_files(folder)]
    found = re.search(r'<template id="art"><img alt="" srcset="([^"]+)"></template>', html)
    assert found, "no template of the picture"
    assert found[1] == ", ".join(f"{name} {size}w" for name, size in zip(names, SIZES))
    # The publish job keeps each of them for 48 hours from tonight (NAMED, HASHED), and the live check asks each of them for a 200 (_Addresses).
    named = [part.split()[0] for _, _, sources in NAMED.findall(html) if sources for part in sources.split(",") if part.split()]
    assert set(names) <= set(named) and all(HASHED.search(name) for name in names)
    assert set(names) <= {address for address, _ in _Addresses(html).found}


def test_the_weight_of_a_first_visit_does_not_count_the_picture(tmp_path):
    _, folder, html = built(tmp_path, night(), drawn(night()))
    template = re.search(r'<template id="art">.*?</template>', html)[0]
    without = html.replace(template, "")
    out = tmp_path / "site"
    (sent, on_disk), (sent_without, on_disk_without) = _weight(html, out, {}), _weight(without, out, {})
    # The four files are not counted: the page grows only by the template's own markup (packed as text when sent).
    assert on_disk - on_disk_without == len(template.encode("utf-8"))
    assert 0 <= sent - sent_without <= len(template.encode("utf-8"))


def test_the_host_and_the_launch_tools_let_the_four_files_go_up():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "launch"))
    from folders import PATHS
    allowed = re.compile(PATHS.replace("{night}", re.escape(DATE)))
    for size in SIZES:
        assert allowed.fullmatch(f"{DATE}/art-{size}.0123456789.webp")
    assert not allowed.fullmatch(f"{DATE}/art-100.0123456789.webp") and not allowed.fullmatch(f"{DATE}/art-64.webp")


def test_no_picture_on_a_night_without_music(tmp_path):
    record = night() | {"piece": None, "recording": None}
    _, folder, html = built(tmp_path, record, drawn(record))
    assert not art_files(folder) and 'id="art"' not in html


def test_no_picture_on_a_photograph_night(tmp_path):
    _, folder, html = built(tmp_path, night(), None)
    assert not art_files(folder) and 'id="art"' not in html


def test_a_drawing_that_cannot_be_painted_leaves_the_night_without_the_picture_and_says_one_word(tmp_path, capsys):
    report, folder, html = built(tmp_path, night(), drawn(night(), body=bytes(range(200))))
    assert report.pictures[DATE]["template"] == "drawing.bin" and report.pictures[DATE]["reason"] is None
    assert not art_files(folder) and 'id="art"' not in html
    assert f"artwork {DATE}: failed" in capsys.readouterr().err


def test_a_painter_error_of_any_kind_is_caught(tmp_path, monkeypatch, capsys):
    def broken(*_, **__):
        raise MemoryError
    monkeypatch.setattr(artwork, "squares", broken)
    report, folder, html = built(tmp_path, night(), drawn(night()))
    assert not art_files(folder) and 'id="art"' not in html and f"artwork {DATE}: failed" in capsys.readouterr().err
