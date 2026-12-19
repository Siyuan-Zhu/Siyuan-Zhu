"""The record behind a listening page: what is read, and what is refused before a page exists."""
import pytest

from src.sound.edition import contrast, read_night
from tests.listen_records import IXID, TEMPLATES, night

DIRECTION_OVERRIDE = chr(0x202E)
HALF_CHARACTER = chr(0xD800)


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
    (("recording", "seconds"), 223.0, "seconds"),
    (("piece", "word"), "LANTERN", "another edition"),
    (("piece", "title"), "The Door" + chr(0xA0) + "Left Open", "piece"),
    (("recording", "shape"), [0.5] * 119, "shape"),
    (("recording", "shape"), [0.5] * 121, "shape"),
    (("recording", "shape"), [0.555] * 120, "shape"),
    (("schema_version",), True, "unsupported record"),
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


def _places(value, path=()):
    """The path of every value in a record, objects and short lists included."""
    if path:
        yield path
    inner = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) and len(value) < 10 else ()
    for key, each in inner:
        yield from _places(each, (*path, key))


@pytest.mark.parametrize("template", ["S1_PLATE", "S1_FRAME"])
@pytest.mark.parametrize("wrong", [[], {}, [[]], 10 ** 400, -1, None, "", True, float("inf"), HALF_CHARACTER],
                         ids=["list", "object", "nested", "huge", "negative", "none", "empty", "true", "infinite", "half"])
def test_no_value_anywhere_breaks_the_reader(template, wrong):
    for path in _places(night(template)):
        record = night(template)
        target = record
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = wrong
        try:
            read_night(record)
        except ValueError:
            pass


@pytest.mark.parametrize("ending, allowed", [
    ("", True), ("&from=app-devsite", False), ("&from=nMVdXt%3D%3D%7CKq3P%2FMM", True),
    ("&from=", False), ("&from=a&from=b", False), ("&from=a&to=b", False), ("&from=" + "a" * 201, False), ("&from=a b", False),
])
def test_jamendo_s_own_mark_may_follow_the_credited_track(ending, allowed):
    record = night()
    record["recording"]["address"] += ending
    if allowed:
        assert read_night(record).audio.endswith(ending)
    else:
        with pytest.raises(ValueError):
            read_night(record)


@pytest.mark.parametrize("address, allowed", [
    ("a/ab/Sample_Piece_(1).ogg", True), ("a/ab/Sample_Piece_%281%29.ogg", True),
    ("transcoded/a/ab/Sample_Piece_%281%29.ogg/Sample_Piece_%281%29.ogg.mp3", True),
    ("transcoded/a/ab/Sample_Piece_%281%29.ogg/Sample_Piece_%281%29.ogg.thetext", False),
    ("transcoded/a/ab/Sample_Piece_%281%29.ogg/Sample_Piece_%281%29.ogg.mp33", False),
    ("a/ab/sample_Piece_(1).ogg", False), ("a/ab/Another_Piece.ogg", False), ("transcoded/a/ab/Another_Piece.ogg/Sample_Piece_%281%29.ogg", False),
])
def test_a_wikimedia_recording_must_be_the_credited_file(address, allowed):
    record = night()
    record["piece"] |= {"source": "Wikimedia Commons", "url": "https://commons.wikimedia.org/wiki/File:Sample_Piece_(1).ogg"}
    record["recording"]["address"] = "https://upload.wikimedia.org/wikipedia/commons/" + address.replace("(", "%28").replace(")", "%29")
    if allowed:
        assert read_night(record).audio
    else:
        with pytest.raises(ValueError, match="not the credited"):
            read_night(record)


@pytest.mark.parametrize("name, ending, allowed", [
    ("src", "", True), ("src", f"?ixid={IXID}&ixlib=rb-4.1.0&fit=crop&crop=entropy,edges", True),
    ("src", "?", False), ("src", "?ixid=" + IXID + "&client_id=abc", False), ("src", "?ixid=" + IXID + "&ixid=" + IXID, False),
    ("src", "?ixid=" + IXID + "&ref=averyexample", False), ("src", "?client%5Fid=abc", False), ("src", "?ixid=" + IXID + "&averyexample", False),
    ("profile", "?client_id=abc", False), ("profile", "?ref=averyexample", False), ("page", "?ref=averyexample", False),
])
def test_an_unsplash_link_holds_only_the_known_names_and_each_once(name, ending, allowed):
    record = night()
    record["photo"][name] = record["photo"][name].partition("?")[0] + ending
    if allowed:
        assert read_night(record).photo_src.endswith(ending)
    else:
        with pytest.raises(ValueError, match=name):
            read_night(record)


@pytest.mark.parametrize("ending", ["?client_id=abc", "?ref=averyexample", "?"])
def test_a_wikimedia_recording_and_its_credit_have_no_query(ending):
    record = night()
    record["piece"] |= {"source": "Wikimedia Commons", "url": "https://commons.wikimedia.org/wiki/File:Sample.ogg"}
    record["recording"]["address"] = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Sample.ogg"
    assert read_night(record).audio
    for part, key in (("recording", "address"), ("piece", "url")):
        changed = {**record, part: {**record[part], key: record[part][key] + ending}}
        with pytest.raises(ValueError):
            read_night(changed)


def test_the_photographer_s_two_links_cannot_be_exchanged():
    record = night()
    photo = record["photo"]
    photo["profile"], photo["page"] = photo["page"], photo["profile"]
    with pytest.raises(ValueError, match="profile"):
        read_night(record)


@pytest.mark.parametrize("credited, played, allowed", [("sample.ogg", "Sample.ogg", True), ("..", "%2E%2E", False), (".", ".", False)])
def test_wikimedia_s_first_letter_is_always_large_and_a_dot_is_no_file(credited, played, allowed):
    record = night()
    record["piece"] |= {"source": "Wikimedia Commons", "url": "https://commons.wikimedia.org/wiki/File:" + credited}
    record["recording"]["address"] = "https://upload.wikimedia.org/wikipedia/commons/a/ab/" + played
    if allowed:
        assert read_night(record).audio
    else:
        with pytest.raises(ValueError):
            read_night(record)


def without_music(record):
    return record | {"piece": None, "recording": None}


def test_an_edition_may_have_no_music():
    found = read_night(without_music(night()))
    assert found.piece is None and found.audio is None and found.shape is None


@pytest.mark.parametrize("left", ["piece", "recording"])
def test_a_piece_and_its_recording_come_together_or_not_at_all(left):
    record = night()
    record[left] = None
    with pytest.raises(ValueError):
        read_night(record)


@pytest.mark.parametrize("missing", ["piece", "recording"])
def test_a_record_must_say_that_it_has_no_music(missing):
    record = without_music(night())
    del record[missing]
    with pytest.raises(ValueError):
        read_night(record)


def test_a_wikimedia_recording_ends_in_mp3_or_ogg_also_when_the_credit_names_the_same_file():
    record = night()
    record["piece"] |= {"source": "Wikimedia Commons", "url": "https://commons.wikimedia.org/wiki/File:Sample.thetext"}
    record["recording"]["address"] = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Sample.thetext"
    with pytest.raises(ValueError, match="not the credited"):
        read_night(record)
