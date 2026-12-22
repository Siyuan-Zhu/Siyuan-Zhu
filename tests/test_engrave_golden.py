"""The drawing is the same on every platform: one invented photograph, one stored hash for each piece of its drawing."""
import hashlib
import io
import json
import platform
import re
import sys
import zlib
from dataclasses import asdict
from pathlib import Path

import numpy
import PIL
import pytest
from PIL import Image, features

from src.sound import drawn, engrave
from tests.shaping import SHAPED
from tests.test_drawn import SCREEN, night
from tests.test_engrave import NIGHT, scene, encoded

# Recorded with the Pillow and numpy of requirements-ci.lock. Change it only with a deliberate refresh of that lock.
# The sealed file and the start column of the strokes differ between platforms by one unit of a 65535-step scale: see PLATFORM_NOTE.
SEALED_SHA256 = {
    "darwin": "49771d8ac30b09012085347b507d628476100ff772baf7486c359dfaa1cfe7b7",
    "linux": "14d99b9c0a777c2a87641470803beece6f70efc2ceab748f284433928954437e",
}
STROKES_START_SHA256 = {
    "darwin": "d19c107936cd1b262bfef35190f05de260a184ffbf0c210007112c8d01aceb23",
    "linux": "e0a66488b42de9fefa2bbf8d9849c2b2c1cdac4d3014a1504c8fa4b7dcf2d996",
}
INK_PIXELS_SHA256 = "2353723d92dd8f8c48990c092501fdc8fb03873ca4ac887a4122d24bfe0f00d0"
DECODED_INK_SHA256 = "a32c1e3567fb6b7ace7f665d944363c549a3a81e63121c75bafcdf7487d30503"
STROKES_WITHOUT_START_SHA256 = "4a8b8692253f97bf94cea171be4f527489cd28fdaeabda7095ee15c9e9048e6e"
INK_WEBP_SHA256 = "ecf4ab0a561fb43dcfd5455f111f142fc824b573a108ec3453a376eaf19b16ef"
# The measured letter boxes of the word drawn over the SCREEN picture, rounded to a tenth of a unit of the sheet.
# Recorded with raqm (HarfBuzz) and the fonts of assets/fonts. A change of font, raqm or HarfBuzz moves them.
LETTERS_SHA256 = "03a554b519a072d8597cbb976910c70c7b828fd1b61814d06d4a57d3ca2a6ab6"


def where() -> str:
    return (f"Pillow {PIL.__version__}, numpy {numpy.__version__}, platform {platform.platform()}, "
            f"raqm {features.version('raqm')}")


PLATFORM_NOTE = (
    "The first float64 step, oklab (numpy power, cbrt and matrix products), differs between macOS arm64 and Linux x86_64 in the last bits. "
    "The float32 rounding inside blur then moves a few pixels of the light maps by about 1e-8, and the one place where the file rounds such a number to an integer, "
    "the start of each stroke on a scale of 65535, turns one of 758 starts over by one unit. The ink picture and every other number of the file are the same."
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bands(data: bytes, count: int = 16) -> list[str]:
    """A short checksum of each of count equal slices, in order: where two byte strings first differ shows as the first band that does."""
    step = -(-len(data) // count)
    return [f"{zlib.crc32(data[i:i + step]):08x}" for i in range(0, len(data), step)]


def sections(data: bytes) -> str:
    """The strokes file cut where pack_strokes cuts it: counts, then one column of each head field, then the start and lay of each stroke, then the steps and tones."""
    count, steps = numpy.frombuffer(data[:8], "<u4").tolist()
    columns, at = {}, 8
    for name in ("x", "y", "steps", "colour step", "start", "lay"):
        columns[name] = data[at:at + 2 * count]
        at += 2 * count
    columns["steps and tones"] = data[at:]
    return f"strokes {count}, steps {steps}; " + ", ".join(f"{name} {sha(part)[:12]}" for name, part in columns.items())


def describe(name: str, data: bytes, pixels: numpy.ndarray | None = None) -> str:
    """What a failure prints about one part of the drawing, so that two platforms can be compared without a second run."""
    text = f"{name}: {len(data)} bytes, sha256 {sha(data)}, bands {bands(data)}"
    if name == "strokes":
        text += f"; {sections(data)}"
    if pixels is not None:
        histogram = numpy.histogram(pixels, bins=8, range=(0, 256))[0].tolist()
        text += (f"; shape {pixels.shape}, dtype {pixels.dtype}, min {pixels.min()}, max {pixels.max()}, mean {pixels.mean():.6f}, "
                 f"histogram {histogram}, row bands {bands(pixels.tobytes())}")
    return text


@pytest.fixture(scope="module")
def parts(tmp_path_factory) -> dict[str, tuple[bytes, numpy.ndarray | None]]:
    """The drawing of scene(7) in the pieces it is made of: the ink picture before it is encoded, the same as the page decodes it, the strokes, the encoded ink picture, the sealed file."""
    tmp_path = tmp_path_factory.mktemp("golden")
    drawing = engrave.engrave_night(encoded(scene(7)), NIGHT, tmp_path)
    ink = numpy.asarray(drawing.ink)
    webp = (tmp_path / f"{NIGHT}-ink.webp").read_bytes()
    decoded = numpy.asarray(Image.open(io.BytesIO(webp)).convert("RGB"))
    strokes = drawing.raw
    count = int.from_bytes(strokes[:4], "little")
    start_at = 8 + 8 * count  # after the counts and the four head columns of 2 bytes a stroke; then the start column, then the lay column
    start = strokes[start_at:start_at + 2 * count]
    without_start = strokes[:start_at] + bytes(len(start)) + strokes[start_at + len(start):]
    return {"ink pixels": (ink.tobytes(), ink), "ink pixels as the page decodes the webp": (decoded.tobytes(), decoded),
            "strokes without their start column": (without_start, None), "start column of the strokes": (start, None), "ink webp": (webp, None), "sealed file": ((tmp_path / f"{NIGHT}.bin").read_bytes(), None)}


def assert_part(parts, name: str, stored: str | dict[str, str]) -> None:
    data, pixels = parts[name]
    if isinstance(stored, dict):
        assert sys.platform in stored, f"No hash of the {name} is recorded for {sys.platform}: it is {sha(data)}. [{where()}] {PLATFORM_NOTE}"
        stored = stored[sys.platform]
    assert sha(data) == stored, (
        f"The drawing differs on this platform in its {name}: it hashes to {sha(data)}, not {stored}. "
        f"Check the Pillow and numpy versions and the platform before changing the stored value. [{where()}] {describe(name, data, pixels)}")


def test_the_ink_picture_of_a_small_photograph_is_the_same_on_this_platform(parts):
    assert_part(parts, "ink pixels", INK_PIXELS_SHA256)


def test_the_ink_picture_as_the_page_decodes_it_is_the_same_on_this_platform(parts):
    assert_part(parts, "ink pixels as the page decodes the webp", DECODED_INK_SHA256)


def test_the_strokes_of_a_small_photograph_are_the_same_on_this_platform_but_for_their_start_column(parts):
    assert_part(parts, "strokes without their start column", STROKES_WITHOUT_START_SHA256)


def test_the_start_column_of_the_strokes_is_the_one_recorded_for_this_platform(parts):
    assert_part(parts, "start column of the strokes", STROKES_START_SHA256)


def test_the_encoded_ink_picture_of_a_small_photograph_is_the_same_on_this_platform(parts):
    assert_part(parts, "ink webp", INK_WEBP_SHA256)


def test_the_sealed_file_of_a_small_photograph_is_the_same_on_this_platform(parts):
    assert_part(parts, "sealed file", SEALED_SHA256)


@SHAPED
def test_the_letters_of_the_drawn_page_are_measured_the_same_on_this_platform(tmp_path):
    layout = drawn.draw_night(encoded(SCREEN), night(), tmp_path)
    boxes = {key: round(value, 1) if isinstance(value, float) else value for key, value in asdict(layout).items()}
    found = hashlib.sha256(json.dumps(boxes, sort_keys=True).encode()).hexdigest()
    assert found == LETTERS_SHA256, (
        f"The letters differ on this platform: the layout of a fixed invented photograph is {boxes}, which hashes to {found}, "
        f"not {LETTERS_SHA256}. Check the fonts, raqm and HarfBuzz before changing the stored value. [{where()}]"
    )


def test_the_two_libraries_that_make_the_pixels_are_pinned_exactly_for_every_install():
    root = Path(__file__).resolve().parents[1]
    assert "-c requirements-ci.lock" in (root / "requirements.txt").read_text().splitlines()
    pins = {m[1].lower() for m in re.finditer(r"^(pillow|numpy)==\d", (root / "requirements-ci.lock").read_text(), re.M | re.I)}
    assert pins == {"pillow", "numpy"}
