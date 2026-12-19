"""The engraving of a photograph: the files of a night, their seal, and what a drawing may not do. Generated pictures only."""
from __future__ import annotations

import ast
import io
import os
import re
import struct
import subprocess
import sys
import time
import zlib
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from src.sound import engrave

NIGHT = "2000-01-01"


def scene(seed: int = 1, size: tuple[int, int] = (900, 600)) -> Image.Image:
    """A dark sky over blurred shapes: smooth enough to be drawn, and the same for the same seed."""
    rng = np.random.default_rng(seed)
    w, h = size
    top, bottom = np.array([12, 18, 40.]), np.array([60, 40, 30.])
    t = np.linspace(0, 1, h)[:, None, None]
    image = Image.fromarray(np.broadcast_to(top * (1 - t) + bottom * t, (h, w, 3)).astype("uint8").copy())
    paint = ImageDraw.Draw(image)
    for _ in range(9):
        x, y, radius = int(rng.integers(0, w)), int(rng.integers(h // 4, h)), int(rng.integers(w // 14, w // 5))
        colour = tuple(int(v) for v in rng.integers(20, 235, 3))
        paint.ellipse((x - radius, y - radius, x + radius, y + radius), fill=colour)
    paint.ellipse((w * .66, h * .08, w * .76, h * .08 + w * .1), fill=(255, 240, 200))
    return image.filter(ImageFilter.GaussianBlur(w / 400))


def encoded(image: Image.Image, form: str = "PNG", **options) -> bytes:
    out = io.BytesIO()
    image.save(out, form, **options)
    return out.getvalue()


@pytest.fixture(scope="module")
def photograph() -> bytes:
    return encoded(scene())


@pytest.fixture(scope="module")
def night(photograph, tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("night")
    engrave.engrave_night(photograph, NIGHT, folder)
    return folder


def header(file: bytes) -> dict:
    length, checksum, ink_length, ink_checksum = np.frombuffer(file, "<u4", 4, 8)
    return {"magic": file[:8], "length": int(length), "checksum": int(checksum), "ink_length": int(ink_length),
            "ink_checksum": int(ink_checksum), "night": file[24:40].rstrip(b"\0").decode(), "body": file[40:]}


def test_a_night_is_two_files_and_nothing_else(night):
    assert sorted(path.name for path in night.iterdir()) == [f"{NIGHT}-ink.webp", f"{NIGHT}.bin"]


def test_the_drawing_file_carries_its_version_its_night_its_length_and_the_checksums_of_itself_and_of_the_ink(night):
    file, ink = (night / f"{NIGHT}.bin").read_bytes(), (night / f"{NIGHT}-ink.webp").read_bytes()
    found = header(file)
    assert found["magic"] == b"DRAWN1\0\0" and found["night"] == NIGHT
    assert found["length"] == len(file)
    assert found["checksum"] == zlib.crc32(found["body"])
    assert (found["ink_length"], found["ink_checksum"]) == (len(ink), zlib.crc32(ink))


def test_the_body_is_as_long_as_its_strokes_and_steps_say(night):
    body = header((night / f"{NIGHT}.bin").read_bytes())["body"]
    strokes, steps = (int(v) for v in np.frombuffer(body, "<u4", 2))
    ends = np.frombuffer(body, "<u2", strokes, 8 + 4 * strokes).astype(int)
    assert strokes > 100 and len(body) == 8 + 12 * strokes + 5 * steps + int((4 * (ends - 1) + 1).sum())


def test_the_ink_picture_is_the_colour_map(night):
    with Image.open(night / f"{NIGHT}-ink.webp") as ink:
        assert ink.format == "WEBP" and ink.size == (engrave.SW, engrave.SH)


def test_the_same_photograph_twice_gives_the_same_files(night, photograph, tmp_path):
    engrave.engrave_night(photograph, NIGHT, tmp_path)
    for name in (f"{NIGHT}.bin", f"{NIGHT}-ink.webp"):
        assert (tmp_path / name).read_bytes() == (night / name).read_bytes()


def test_a_night_that_is_not_plain_is_refused_before_anything_is_drawn_or_written(photograph, tmp_path):
    for name in ("", "a" * 17, "../x", "a b", "night.bin", "nuit\xe9", "a/b"):
        with pytest.raises(ValueError):
            engrave.engrave_night(photograph, name, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_a_photograph_that_gives_no_drawing_takes_the_old_files_of_that_night_away(tmp_path):
    for name in (f"{NIGHT}.bin", f"{NIGHT}-ink.webp", "2000-01-02.bin"):
        (tmp_path / name).write_bytes(b"old")
    with pytest.raises(engrave.NoDrawing):
        engrave.engrave_night(encoded(Image.new("RGB", (900, 600), (120, 120, 120))), NIGHT, tmp_path)
    assert [path.name for path in tmp_path.iterdir()] == ["2000-01-02.bin"]


def test_a_fault_while_writing_leaves_the_folder_as_it_was(photograph, tmp_path, monkeypatch):
    (tmp_path / f"{NIGHT}.bin").write_bytes(b"old")
    real = Path.write_bytes

    def fail_on_the_second(path, data):
        if path.name.startswith(f"{NIGHT}.bin"):
            raise OSError("disk full")
        return real(path, data)

    monkeypatch.setattr(Path, "write_bytes", fail_on_the_second)
    with pytest.raises(OSError):
        engrave.engrave_night(photograph, NIGHT, tmp_path)
    assert [(path.name, path.read_bytes()) for path in tmp_path.iterdir()] == [(f"{NIGHT}.bin", b"old")]


def test_a_fault_after_the_first_rename_leaves_no_file_of_that_night(photograph, tmp_path, monkeypatch):
    real = os.replace

    def fail_on_the_drawing(source, target):
        if str(target).endswith(".bin"):
            raise OSError("gone")
        real(source, target)

    monkeypatch.setattr(os, "replace", fail_on_the_drawing)
    with pytest.raises(OSError):
        engrave.engrave_night(photograph, NIGHT, tmp_path)
    assert list(tmp_path.iterdir()) == []


def png_that_says(width: int, height: int) -> bytes:
    """A PNG whose header gives this size and whose data is one row: it costs nothing to make and a lot to decode."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    row = zlib.compress(b"\0" + b"\x80\x80\x80" * width)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", row) + chunk(b"IEND", b""))


def checks(width: int = 1600, height: int = 1100) -> Image.Image:
    x, y = np.meshgrid(np.arange(width), np.arange(height))
    return Image.fromarray((((x // 3 + y // 3) % 2) * 255).astype("uint8")).convert("RGB")


def noise() -> Image.Image:
    return Image.fromarray(np.random.default_rng(3).integers(0, 256, (1100, 1600, 3), dtype="uint8"))


def reason_of(photograph: bytes, **options) -> str:
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.draw_photograph(photograph, **options)
    return refused.value.reason


@pytest.mark.parametrize("name,photograph,reason", [
    ("one tone", encoded(Image.new("RGB", (900, 600), (90, 90, 90))), "one_tone"),
    ("one small light in black", encoded(Image.new("RGB", (900, 600), (0, 0, 0))), "one_tone"),
    ("noise", encoded(noise()), "noise"),
    ("a fine grid", encoded(checks()), "noise"),
    ("not a picture", b"This is a letter, not a picture.\n" * 50, "not_a_picture"),
    ("nothing", b"", "not_a_picture"),
    ("a page of html", b"<!doctype html><html><body>Not found</body></html>", "not_a_picture"),
    ("a kind of picture we do not read", encoded(scene(), "BMP"), "not_a_picture"),
    ("one pixel", encoded(Image.new("RGB", (1, 1), (120, 10, 10))), "too_small"),
    ("cut png", encoded(scene())[:6000], "damaged"),
    ("cut jpeg", encoded(scene(), "JPEG", quality=90)[:3000], "damaged"),
    ("more points than we draw", png_that_says(5000, 5000), "too_large"),
    ("a header of billions of points", png_that_says(60000, 40000), "too_large"),
])
def test_a_picture_that_gives_no_drawing_says_why(name, photograph, reason):
    assert reason_of(photograph) == reason


@pytest.mark.parametrize("size,reason", [
    ((675, 450), "one_tone"), ((1350, 900), "one_tone"), ((674, 450), "too_small"), ((675, 449), "too_small"), ((450, 675), "too_small"),
    ((1000, 300), "too_small"), ((300, 1000), "too_small"), ((8, 8), "too_small"),
])
def test_a_picture_smaller_than_675_by_450_once_cut_to_the_sheet_is_too_small_to_draw(size, reason):
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.draw_here(encoded(Image.new("RGB", size, (90, 90, 90))))
    assert refused.value.reason == reason


def test_a_picture_of_too_many_bytes_is_refused_before_it_is_read():
    assert reason_of(b"\x89PNG" + bytes(engrave.MAX_BYTES)) == "file_too_big"


def test_the_largest_picture_we_take_is_not_refused_for_its_size():
    wide = png_that_says(engrave.MAX_PIXELS // 3000, 3000)
    assert reason_of(wide) not in ("too_large", "file_too_big")


def test_a_drawing_that_runs_out_of_time_stops_with_that_reason(photograph):
    assert reason_of(photograph, seconds=0) == "too_slow"


def test_a_drawing_that_runs_out_of_memory_stops_with_that_reason(photograph, monkeypatch):
    def too_much(*args, **options):
        raise MemoryError

    monkeypatch.setattr(engrave, "draw", too_much)
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.draw_here(photograph)
    assert refused.value.reason == "too_much_memory"


def test_a_picture_that_gives_no_drawing_gives_no_file(tmp_path):
    with pytest.raises(engrave.NoDrawing):
        engrave.engrave_night(encoded(noise()), NIGHT, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_a_picture_is_turned_as_the_camera_held_it():
    upright = scene(5, (200, 120))
    exif = Image.Exif()
    exif[0x0112] = 6  # the camera was turned: the stored points lie on their side
    stored = upright.rotate(90, expand=True)
    assert engrave.decode(encoded(stored, "PNG", exif=exif)).tobytes() == stored.transpose(Image.ROTATE_270).tobytes()


def test_transparent_places_are_grey():
    image = Image.new("RGBA", (40, 40), (255, 0, 0, 0))
    image.putpixel((3, 3), (255, 0, 0, 255))
    flat = engrave.decode(encoded(image))
    assert flat.mode == "RGB" and flat.getpixel((20, 20)) == (128, 128, 128) and flat.getpixel((3, 3)) == (255, 0, 0)


def test_sixteen_bits_are_scaled_to_eight():
    levels = np.tile(np.arange(0, 65536, 257, dtype="uint16"), (16, 1))[:, :256]
    flat = engrave.decode(encoded(Image.fromarray(levels)))
    assert [flat.getpixel((x, 0)) for x in (0, 1, 128, 255)] == [(0, 0, 0), (1, 1, 1), (128, 128, 128), (255, 255, 255)]


def test_sixteen_bits_that_are_already_small_are_not_scaled():
    flat = engrave.decode(encoded(Image.fromarray(np.full((16, 16), 7, dtype="uint16"))))
    assert flat.getpixel((0, 0)) == (7, 7, 7)


# The peak of the drawing's own program. On Linux ru_maxrss also keeps the peak that the process had before it became this program, which is that
# of the test run that started it; VmHWM begins anew with the program.
MEMORY_MB = 600
CHILD = """
import re, resource, sys
from src.sound import engrave
try:
    engrave.draw_here(open(sys.argv[1], "rb").read())
except engrave.NoDrawing as refused:
    print(refused.reason)
if sys.platform == "linux":
    print(int(re.search(r"VmHWM:\\s+(\\d+) kB", open("/proc/self/status").read())[1]))
else:
    print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
"""


def test_the_largest_picture_takes_less_than_600_mb_and_less_than_a_minute(tmp_path):
    width = int((engrave.MAX_PIXELS * 1.5) ** .5)
    image = scene(2, (900, 600)).resize((width, engrave.MAX_PIXELS // width), Image.BILINEAR).convert("RGBA")
    path = tmp_path / "largest.png"
    path.write_bytes(encoded(image))
    del image
    child = subprocess.run([sys.executable, "-c", CHILD, str(path)], capture_output=True, text=True, timeout=engrave.SECONDS,
                           cwd=Path(__file__).resolve().parents[1])
    peak = int(child.stdout.split()[-1]) / (2 ** 20 if sys.platform == "darwin" else 2 ** 10)
    print(f"the largest picture took {peak:.0f} MB")
    assert child.returncode == 0 and child.stdout.split()[0].isdigit() and peak < MEMORY_MB, (child.stdout, child.stderr)


def drawing_with(**changes) -> engrave.Drawing:
    plain = engrave.Drawing(b"", Image.new("RGB", (1, 1)), "night", .3, 700, 9000, .2, .25, .1)
    return replace(plain, **changes)


@pytest.mark.parametrize("changes,kilobytes,reason", [
    ({}, 200, None),
    ({"ink_share": .145}, 200, None),
    ({"ink_share": .144}, 200, "ink_too_light"),
    ({"ink_share": .62}, 200, None),
    ({"ink_share": .621}, 200, "ink_too_dark"),
    ({"chroma": .03}, 200, None),
    ({"chroma": .029}, 200, "colour_too_flat"),
    ({}, 399, None),
    ({}, 400, "drawing_too_big"),
])
def test_the_numbers_of_the_marks_say_whether_the_drawing_may_stand(changes, kilobytes, reason):
    assert engrave.breaks_marks(drawing_with(**changes), kilobytes * 1024) == reason


def grey_with_a_window(window: bool) -> bytes:
    """A dark grey picture; with the window, a small lit orange one in it."""
    image = scene().convert("L").convert("RGB")
    if window:
        ImageDraw.Draw(image).rectangle((135, 105, 285, 225), fill=(255, 140, 40))
    return encoded(image)


def test_a_dark_picture_with_a_small_coloured_window_is_drawn(tmp_path):
    drawing = engrave.engrave_night(grey_with_a_window(True), NIGHT, tmp_path)
    assert drawing.ground == "night" and drawing.chroma >= .03 and (tmp_path / f"{NIGHT}.bin").exists()


def test_the_same_picture_without_colour_gives_no_drawing_and_no_file(tmp_path):
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.engrave_night(grey_with_a_window(False), NIGHT, tmp_path)
    assert refused.value.reason == "colour_too_flat" and list(tmp_path.iterdir()) == []


def test_a_drawing_that_stands_is_inside_the_marks(night, photograph):
    drawing = engrave.draw_photograph(photograph)
    size = sum(path.stat().st_size for path in night.iterdir())
    assert engrave.breaks_marks(drawing, size) is None and .145 <= drawing.ink_share <= .62 and drawing.chroma >= .03


def test_the_engraving_needs_nothing_but_the_standard_library_numpy_and_pillow():
    tree = ast.parse(Path(engrave.__file__).read_text())
    names = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    names |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert names <= set(sys.stdlib_module_names) | {"numpy", "PIL"}


def own_ink(night_colours: bool = True) -> tuple[str, np.ndarray]:
    """The page's own ink on its ground: light on a night, dark on paper."""
    text = "#eef2f6" if night_colours else "#1b1e22"
    return text, np.array([int(text[i:i + 2], 16) for i in (1, 3, 5)], float)


def window_picture(night_colours: bool = True) -> Image.Image:
    if night_colours:
        image = scene().convert("L").convert("RGB")
    else:
        image = Image.new("RGB", (900, 600), (235, 232, 224))
        ImageDraw.Draw(image).ellipse((100, 100, 300, 300), fill=(150, 150, 150))
    ImageDraw.Draw(image).rectangle((135, 105, 285, 225), fill=(255, 140, 40))
    return image


def test_where_the_photograph_has_no_colour_the_ink_stays_the_pages_own():
    text, own = own_ink()
    grey = Image.new("RGB", (900, 600), (120, 120, 120))
    ink = engrave.hues(Image.new("RGB", (engrave.SW, engrave.SH), (200, 90, 90)), grey, "night", own / 255, 0.)
    assert np.abs(np.asarray(ink, float) - own).max() <= 1


def test_where_the_photograph_has_colour_the_ink_takes_its_hue_and_is_never_lighter_than_the_ink_on_a_night():
    text, own = own_ink()
    start = Image.new("RGB", (engrave.SW, engrave.SH), tuple(int(v) for v in own))
    ink = np.asarray(engrave.hues(start, window_picture(), "night", own / 255, .15), float)
    window = ink[70:90, 80:120].mean((0, 1))
    assert window[0] > window[2] + 20 and np.abs(ink[-20:, -20:] - own).max() <= 1
    assert (engrave.oklab(ink / 255)[..., 0] <= engrave.oklab(own / 255)[0] + .003).all()


def test_on_paper_the_coloured_ink_is_never_darker_than_the_ink_of_the_page():
    text, own = own_ink(False)
    start = Image.new("RGB", (engrave.SW, engrave.SH), tuple(int(v) for v in own))
    ink = np.asarray(engrave.hues(start, window_picture(False), "paper", own / 255, .15), float)
    assert (engrave.oklab(ink / 255)[..., 0] >= engrave.oklab(own / 255)[0] - .003).all() and ink[100:150, 80:110].std() > 0


def test_a_drawing_takes_the_ink_colour_of_the_page_it_is_for():
    drawing = engrave.draw_photograph(grey_with_a_window(True), own="#102030")
    assert np.abs(np.asarray(drawing.ink, float)[-5:, -5:] - (16, 32, 48)).max() <= 1


def test_an_ink_colour_that_is_not_a_colour_is_refused():
    for own in ("red", "#12345", "#12345g", "102030"):
        with pytest.raises(ValueError):
            engrave.draw_photograph(grey_with_a_window(True), own=own)


@pytest.mark.parametrize("error", [struct.error("bad exif"), TypeError("bad exif"), KeyError(274), ValueError("bad exif"), IndexError("bad exif"),
                                   ZeroDivisionError("bad exif"), RecursionError("bad exif")])
def test_whatever_breaks_while_the_turn_of_a_picture_is_read_gives_no_drawing(photograph, monkeypatch, error):
    def breaks(image, **options):
        raise error

    monkeypatch.setattr(engrave.ImageOps, "exif_transpose", breaks)
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.decode(photograph)
    assert refused.value.reason == "damaged"


def test_whatever_breaks_while_a_picture_is_opened_gives_no_drawing(photograph, monkeypatch):
    def breaks(*args, **options):
        raise TypeError("a decoder that raises what it likes")

    monkeypatch.setattr(engrave.Image, "open", breaks)
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.decode(photograph)
    assert refused.value.reason == "not_a_picture"


def ask(code: str, seconds: float = 20.):
    """The drawing asked of a child that runs this code instead of the engraving."""
    return engrave.ask_child([sys.executable, "-c", code], b"", seconds)


def test_a_child_that_does_not_end_is_killed_at_its_time_and_gives_no_drawing():
    begun = time.monotonic()
    with pytest.raises(engrave.NoDrawing) as refused:
        ask("import time; time.sleep(60)", seconds=1)
    assert refused.value.reason == "too_slow" and time.monotonic() - begun < 10


def test_a_drawing_that_takes_longer_than_its_time_gives_no_drawing_and_no_file(photograph, tmp_path):
    begun = time.monotonic()
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.engrave_night(photograph, NIGHT, tmp_path, seconds=1.5)
    assert refused.value.reason == "too_slow" and time.monotonic() - begun < 10 and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("code,detail", [
    ("import os, signal; os.kill(os.getpid(), signal.SIGKILL)", "signal 9"),
    ("import sys; sys.exit(3)", "exit 3"),
    ("raise RuntimeError('a fault of ours')", "exit 1"),
    ("import sys; sys.stdout.buffer.write(b'not an answer')", "answer"),
    ("import sys; sys.stdout.buffer.write(bytes(8))", "answer"),
    ("", "answer"),
])
def test_a_child_that_dies_or_answers_wrongly_gives_no_drawing_and_says_how(code, detail):
    with pytest.raises(engrave.NoDrawing) as refused:
        ask(code)
    assert refused.value.reason == "child_died" and detail in str(refused.value)


def test_a_child_that_dies_after_its_answer_is_not_believed():
    answer = engrave.frame({"status": "refused", "reason": "noise"})
    with pytest.raises(engrave.NoDrawing) as refused:
        ask("import sys; sys.stdout.buffer.write(%r); sys.exit(2)" % answer)
    assert refused.value.reason == "child_died"


def test_a_child_that_is_missing_gives_no_drawing():
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.ask_child(["/nonexistent/python"], b"", 5)
    assert refused.value.reason == "child_died"


@pytest.mark.parametrize("header", [
    {"status": "refused", "reason": "x" * 500 + "\n<script>"},
    {"status": "refused", "reason": "child_slow"},
    {"status": "refused"},
    {"status": "maybe"},
    {"status": "ok"},
    {"status": "ok", "ground": "sky", "light": .5, "strokes": 1, "nodes": 1, "detail": 0, "ink_share": .3, "chroma": .1},
    {"status": "ok", "ground": "night", "light": float("nan"), "strokes": 1, "nodes": 1, "detail": 0, "ink_share": .3, "chroma": .1},
    {"status": "ok", "ground": "night", "light": .5, "strokes": "1", "nodes": 1, "detail": 0, "ink_share": .3, "chroma": .1},
])
def test_a_child_that_answers_with_what_it_should_not_is_not_believed(header):
    answer = engrave.frame(header, b"raw", bytes(engrave.SW * engrave.SH * 3))
    with pytest.raises(engrave.NoDrawing) as refused:
        ask("import sys; sys.stdout.buffer.write(%r)" % answer)
    assert refused.value.reason == "child_died"


def test_the_picture_of_a_child_must_be_the_size_of_the_colour_map():
    header = {"status": "ok", "ground": "night", "light": .5, "strokes": 1, "nodes": 1, "detail": 0, "ink_share": .3, "chroma": .1}
    answer = engrave.frame(header, b"raw", bytes(10))
    with pytest.raises(engrave.NoDrawing) as refused:
        ask("import sys; sys.stdout.buffer.write(%r)" % answer)
    assert refused.value.reason == "child_died"


@pytest.mark.parametrize("data", [b"", b"DRAWNANS", b"DRAWNANS" + bytes(4), b"DRAWNANS" + struct.pack("<I", 2 ** 31) + b"{}",
                                  b"DRAWNANS" + struct.pack("<I", 2) + b"[]", b"DRAWNANS" + struct.pack("<I", 14) + b'{"sizes": [9]}',
                                  b"DRAWNANS" + struct.pack("<I", 15) + b'{"sizes": [-1]}', b"DRAWNANS" + struct.pack("<I", 2) + b"\xff\xfe"])
def test_a_frame_that_is_cut_or_does_not_add_up_is_refused(data):
    with pytest.raises(ValueError):
        engrave.unframe(data)


def test_a_frame_comes_back_as_it_went():
    assert engrave.unframe(engrave.frame({"a": 1}, b"xy", b"", b"z")) == ({"a": 1, "sizes": [2, 0, 1]}, [b"xy", b"", b"z"])


def test_every_reason_of_the_engraving_is_in_the_list_of_reasons():
    source = Path(engrave.__file__).read_text()
    said = set(re.findall(r'NoDrawing\("(\w+)"', source)) | set(re.findall(r'return "(\w+)"', source))
    assert said <= set(engrave.REASONS) and "child_died" in engrave.REASONS and "too_slow" in engrave.REASONS


def test_the_photograph_is_never_read_in_the_process_that_asks(photograph, monkeypatch):
    def not_here(*args, **options):
        raise AssertionError("decoded in the parent")

    monkeypatch.setattr(engrave, "decode", not_here)
    monkeypatch.setattr(engrave.Image, "open", not_here)
    assert engrave.draw_photograph(photograph).strokes > 100


def test_a_refusal_of_the_child_comes_back_with_its_reason(tmp_path):
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.draw_photograph(encoded(noise()))
    assert refused.value.reason == "noise" and "fine detail" in str(refused.value)


def test_a_drawing_that_comes_back_from_the_child_is_the_drawing_made_here(photograph):
    here = engrave.draw_here(photograph, own="#102030")
    there = engrave.draw_photograph(photograph, own="#102030")
    assert there == here


class Recorder:
    """A watch that says from where it is asked, and runs out when asked from the n-th place it has not been asked from before."""

    sites: list = []
    run_out_at = None

    def __init__(self, seconds):
        pass

    def check(self):
        frame = sys._getframe(1)
        site = (frame.f_code.co_name, frame.f_lineno)
        if site not in self.sites:
            self.sites.append(site)
            if len(self.sites) == self.run_out_at:
                raise engrave.NoDrawing("too_slow")


def test_the_time_is_asked_at_every_step_and_in_every_loop_of_the_drawing(photograph, monkeypatch):
    monkeypatch.setattr(engrave, "Watch", Recorder)
    monkeypatch.setattr(Recorder, "sites", [])
    monkeypatch.setattr(Recorder, "run_out_at", None)
    engrave.draw_here(photograph)
    assert [name for name, _ in Recorder.sites] == ["draw", "draw", "flow", "join", "gaps", "draw"]


@pytest.mark.parametrize("place", range(1, 7))
def test_a_drawing_stops_at_each_place_where_the_time_is_asked(photograph, monkeypatch, place):
    monkeypatch.setattr(engrave, "Watch", Recorder)
    monkeypatch.setattr(Recorder, "sites", [])
    monkeypatch.setattr(Recorder, "run_out_at", place)
    with pytest.raises(engrave.NoDrawing) as refused:
        engrave.draw_here(photograph)
    assert refused.value.reason == "too_slow" and len(Recorder.sites) == place


def test_the_picture_of_the_colours_is_renamed_first_and_the_drawing_last(photograph, tmp_path, monkeypatch):
    renamed, real = [], os.replace

    def note(source, target):
        renamed.append(Path(target).name)
        real(source, target)

    monkeypatch.setattr(os, "replace", note)
    engrave.engrave_night(photograph, NIGHT, tmp_path)
    assert renamed == [f"{NIGHT}-ink.webp", f"{NIGHT}.bin"]


def test_a_drawing_of_the_scene_covers_the_part_of_the_sheet_that_it_was_measured_to(photograph):
    assert engrave.draw_here(photograph).ink_share == pytest.approx(.2711, abs=.003)
