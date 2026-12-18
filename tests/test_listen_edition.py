"""The record behind a listening page: what is read, and what is refused before a page exists."""
import pytest

from src.sound.edition import contrast, read_night
from tests.listen_records import TEMPLATES, night

DIRECTION_OVERRIDE = chr(0x202E)


@pytest.mark.parametrize("template", TEMPLATES)
def test_every_template_is_read(template):
    read = read_night(night(template))
    assert read.template == template
    assert " ".join(line.text for line in read.phrase_lines) == read.phrase
    assert read.seconds == 223 and len(read.shape) == 120


def test_an_unknown_template_is_refused():
    with pytest.raises(ValueError, match="unknown template"):
        read_night({**night(), "template": "S1_NEW"})


def test_a_recording_without_loudness_is_read():
    record = night()
    record["recording"]["shape"] = None
    assert read_night(record).shape is None


@pytest.mark.parametrize("value", [None, [], "text", {"schema_version": 2}])
def test_something_else_is_refused(value):
    with pytest.raises(ValueError, match="unsupported record"):
        read_night(value)


@pytest.mark.parametrize("path, value, reason", [
    (("date",), "2030-2-3", "date"),
    (("word",), " Lantern", "word"),
    (("word",), "Lan" + DIRECTION_OVERRIDE + "tern", "hidden character"),
    (("alt",), "", "alt"),
    (("height",), float("nan"), "height"),
    (("photo_width",), True, "photo_width"),
    (("centred",), 1, "centred"),
    (("lines", "word", "font"), "comic", "unknown font"),
    (("lines", "word", "align"), "justify", "unknown alignment"),
    (("lines", "word", "text"), "Another", "not the word and the phrase"),
    (("lines", "phrase"), [], "not the word and the phrase"),
    (("photo", "src"), "http://images.unsplash.com/photo-1", "src"),
    (("photo", "src"), "https://images.unsplash.com.example.org/photo-1", "src"),
    (("photo", "src"), "https://images.unsplash.com/photo-1'onerror=x", "src"),
    (("photo", "profile"), "https://example.org/@averyexample", "profile"),
    (("photo", "name"), "", "name"),
    (("piece", "licence"), "CC BY-NC 4.0", "licence"),
    (("piece", "date"), "2030-02-04", "another edition"),
    (("piece", "word"), "Candle", "another edition"),
    (("recording", "address"), "https://example.org/song.mp3", "not on the named source"),
    (("recording", "address"), "https://prod-1.storage.jamendo.com/?trackid=1000002&format=mp32", "not the credited track"),
    (("recording", "seconds"), 0, "seconds"),
    (("recording", "shape"), [0.5] * 3, "shape"),
    (("recording", "shape"), [2] * 120, "shape"),
])
def test_a_wrong_value_is_refused_by_name(path, value, reason):
    record = night()
    target = record
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError, match=reason):
        read_night(record)


def test_lettering_on_a_photograph_needs_its_measured_ink():
    record = {**night("S1_FRAME"), "ink": {"word": "white", "phrase": "#fafafa", "stop": "#f0f0f0"}}
    with pytest.raises(ValueError, match="ink"):
        read_night(record)


def test_text_too_weak_to_read_is_refused():
    record = night()
    record["colours"]["light"]["quiet"] = "#c9bdbb"
    with pytest.raises(ValueError, match="light quiet is too weak"):
        read_night(record)


def test_the_contrast_of_black_and_white():
    assert contrast("#000000", "#ffffff") == pytest.approx(21)
