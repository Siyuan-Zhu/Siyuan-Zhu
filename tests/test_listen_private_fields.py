"""A private field planted in every input of the listening page never reaches a public file, an answer or a printed line."""
import base64
import copy
import hashlib
import json
import shutil
import struct

import pytest

from scripts import export_public_release as export
from scripts import write_listen_record
from src.sound import handover
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH, is_webp
from tests.listen_records import IXID, feed_entry, half_of, night as whole_night
from tests.test_listen_export import LATER, PLATES, check, listen_files, listen_record, recording, tree
from tests.test_listen_handover import DAY, LIGHT, FakeStore, bind_plates, change_entry, document, make_root, store_with

MARK = "planted private text"
RECORD_PATH = f"data/listen/{DAY}.json"
# The places where the page shows a text of somebody else's, so a plain text passes there: no check can know better.
# While the feed holds the night, the photographer's name must be the feed's. A text can also stand inside a valid value:
# see the last two tests.
FREE_TEXT = {("photo", "name"), ("piece", "title"), ("piece", "maker")}


def objects(value, path=()):
    """The path of every object inside a value, itself included."""
    if isinstance(value, dict):
        yield path
    for key, inner in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield from objects(inner, (*path, key))


def places(value, path=()):
    """The path of every value; of a long list only the first."""
    if path:
        yield path
    inner = value.items() if isinstance(value, dict) else list(enumerate(value))[:1 if len(value) > 10 else 10] if isinstance(value, list) else ()
    for key, each in inner:
        yield from places(each, (*path, key))


def changed(value, path, new):
    value = copy.deepcopy(value)
    target = value
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = new
    return value


def with_key_twice(value, path):
    """JSON in which the object at path holds its first key twice, the planted text first."""
    spot = "@spot@"
    target = value
    for key in path:
        target = target[key]
    name, content = next(iter(target.items()))
    text = json.dumps(changed(value, (*path, name), spot))
    return text.replace(json.dumps(spot), f"{json.dumps(MARK)}, {json.dumps(name)}: {json.dumps(content)}")


def join_and_look(root, store, capsys, monkeypatch):
    """Run the join as the command does; whether the planted text is in a public file, the answer or the output."""
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    folder = root / "data/listen"
    shutil.rmtree(folder, ignore_errors=True)  # a refusal leaves an earlier night where it is
    monkeypatch.setattr(write_listen_record, "ROOT", root)
    write_listen_record.main([DAY], store)
    printed = capsys.readouterr()
    answer = handover.join(DAY, store, root)
    files = b"".join(path.name.encode() + path.read_bytes() for path in folder.iterdir()) if folder.exists() else b""
    return MARK in printed.out + printed.err + str(answer) or MARK.encode() in files


@pytest.mark.parametrize("template", ["S1_PLATE", "S1_FRAME"])
def test_no_place_of_the_half_lets_a_private_field_through(template, tmp_path, capsys, monkeypatch):
    root, half = make_root(tmp_path, template), half_of(template)
    for path in objects(half):
        assert not join_and_look(root, store_with(changed(half, (*path, "planted"), MARK)), capsys, monkeypatch), path
        assert not join_and_look(root, store_with(changed(half, (*path, MARK), 1)), capsys, monkeypatch), path
    for path in places(half):
        for wrapped in (MARK, {"planted": MARK}, [MARK]):
            assert not join_and_look(root, store_with(changed(half, path, wrapped)), capsys, monkeypatch), path


@pytest.mark.parametrize("field", ["planted", "reason", "kind", "date", "written_at", "publication_id"])
def test_the_saved_document_and_the_stored_choice_give_nothing_away(field, tmp_path, capsys, monkeypatch):
    root = make_root(tmp_path)
    choice = {"kind": "soundtrack", "date": DAY, "reason": "no_title_fits", "unsaid": MARK}
    for half in (half_of(), None):
        records = {f"listen:{DAY}": {**document(half), field: MARK}, f"soundtrack:{DAY}": {**choice, field: MARK}}
        assert not join_and_look(root, FakeStore(records), capsys, monkeypatch)
        assert not join_and_look(root, FakeStore({f"listen:{DAY}": document(half), f"soundtrack:{DAY}": choice}), capsys, monkeypatch)


@pytest.mark.parametrize("name", [SOUNDTRACK_PATH, RECORDING_PATH])
def test_no_place_of_the_piece_or_the_recording_file_lets_a_private_field_through(name, tmp_path, capsys, monkeypatch):
    root = make_root(tmp_path)
    content = json.loads((root / name).read_text(encoding="utf-8"))
    (root / name).write_text(with_key_twice(content, ()), encoding="utf-8")
    assert not join_and_look(root, store_with(), capsys, monkeypatch)
    planted = [{**content, "planted": MARK}, {**content, MARK: 1}]
    planted += [changed(content, path, new) for path in places(content) for new in (MARK, {"planted": MARK}, [MARK])]
    for value in planted:
        (root / name).write_text(json.dumps(value), encoding="utf-8")
        passed = join_and_look(root, store_with(), capsys, monkeypatch)
        assert passed == (name == SOUNDTRACK_PATH and MARK in (value["title"], value["maker"])), value


def test_the_feed_and_the_manifest_give_nothing_away(tmp_path, capsys, monkeypatch):
    root = make_root(tmp_path)
    feed = {"entries": [{**feed_entry(whole_night(date=DAY)), "planted": MARK}], "planted": MARK}
    (root / "data/pulse_feed.json").write_text(json.dumps(feed), encoding="utf-8")
    bind_plates(root, planted=MARK)
    assert not join_and_look(root, store_with(), capsys, monkeypatch)
    assert (root / RECORD_PATH).is_file()
    # The same text as the id in all three places: they agree, and still it is not an id.
    feed["entries"][0]["publication_id"] = MARK
    (root / "data/pulse_feed.json").write_text(json.dumps(feed), encoding="utf-8")
    bind_plates(root, publication_id=MARK)
    store = FakeStore({f"listen:{DAY}": {**document(half_of()), "publication_id": MARK}})
    assert not join_and_look(root, store, capsys, monkeypatch)


@pytest.mark.parametrize("query", ["?client_id=planted", "?ixid=abc&planted=1", "?planted", "?ixid=abc&ixid=planted", "?ixid=abc#planted"])
def test_the_query_of_an_address_holds_no_private_name(query, tmp_path):
    night = listen_record()
    for path in (("photo", "src"), ("photo", "profile"), ("photo", "page"), ("piece", "url"), ("recording", "address")):
        target = night[path[0]][path[1]].partition("?")[0]
        files = {**listen_files(), RECORD_PATH: json.dumps(changed(night, path, target + query))}
        assert check(tmp_path, files, piece=False) == {DAY: "wrong_file"}, path


@pytest.mark.parametrize("template", ["S1_PLATE", "S1_FRAME"])
def test_no_place_of_a_committed_record_lets_a_private_field_through_the_export(template, tmp_path):
    night = {**whole_night(template, DAY), "plates": PLATES}

    def kept(text):
        return check(tmp_path, {**listen_files(), RECORD_PATH: text}, piece=False) == {}
    assert kept(json.dumps(night))
    for path in objects(night):
        assert not kept(json.dumps(changed(night, (*path, "planted"), MARK))), path
        assert not kept(with_key_twice(night, path)), path
    assert {path for path in places(night) if kept(json.dumps(changed(night, path, MARK)))} == FREE_TEXT
    for path in places(night):
        for wrapped in ({"planted": MARK}, [MARK]):
            assert not kept(json.dumps(changed(night, path, wrapped))), path


def test_no_place_of_a_committed_recording_lets_a_private_field_through_the_export(tmp_path):
    content = recording()
    texts = [with_key_twice(content, ()), json.dumps({**content, "planted": MARK})]
    texts += [json.dumps(changed(content, path, new)) for path in places(content) for new in (MARK, {"planted": MARK}, [MARK])]
    for text in texts:
        assert "recording" in check(tmp_path, {RECORDING_PATH: text}), text


@pytest.mark.parametrize("chunk", [b"EXIF", b"XMP ", b"note"])
def test_a_plate_with_a_text_beside_the_picture_is_refused(chunk, tmp_path):
    text = MARK.encode()
    body = LIGHT[12:] + chunk + struct.pack("<I", len(text)) + text
    plate = b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body
    assert is_webp(LIGHT) and not is_webp(plate)
    assert check(tmp_path, {**listen_files(), f"data/listen/{DAY}.webp": plate}) == {DAY: "wrong_file"}


def mark_of(text):
    """The photograph's mark with this text inside it."""
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


HIDDEN_TEXT = "the-text-of-a-post"
PHOTO = "https://images.unsplash.com/photo-0000000000000-0123456789ab"
INSIDE_VALUES = {
    ("photo", "src"): [
        f"https://images.unsplash.com/{HIDDEN_TEXT}", f"https://images.unsplash.com/photo-0000000000000-{HIDDEN_TEXT}",
        f"{PHOTO}/{HIDDEN_TEXT}", f"{PHOTO}-{HIDDEN_TEXT}", f"https://images.unsplash.com/{HIDDEN_TEXT}/photo-0000000000000-0123456789ab",
        f"https://images.unsplash.com/photo-{'1' * 40}-0123456789ab", f"https://images.unsplash.com/photo-0000000000000-{'ab' * 20}",
        f"{PHOTO}?ixid={HIDDEN_TEXT}", f"{PHOTO}?ixid={mark_of('the text of a post')}", f"{PHOTO}?ixid={mark_of(HIDDEN_TEXT)}", f"{PHOTO}?ixid={mark_of('3|0|lantern')}", f"{PHOTO}?ixid={mark_of('3|0|0|1|search|1|lantern||0')}",
        f"{PHOTO}?ixid={mark_of('3|0|0|1|Search|1|lantern||0')}", f"{PHOTO}?ixid={mark_of(chr(7) * 5)}", f"{PHOTO}?ixid={mark_of(chr(233) * 5)}",
        f"{PHOTO}?ixid=" + "A" * 204, f"{PHOTO}?ixid={IXID}%3D%3D", f"{PHOTO}?ixid=", f"{PHOTO}?ixid=QR",
        f"{PHOTO}?ixlib={HIDDEN_TEXT}", f"{PHOTO}?ixlib=rb-4.1.{'1' * 30}", f"{PHOTO}?fit={HIDDEN_TEXT}", f"{PHOTO}?crop=entropy,{HIDDEN_TEXT}",
    ],
    ("photo", "page"): [f"https://unsplash.com/photos/exampleid/{HIDDEN_TEXT}", "https://unsplash.com/photos/" + "a" * 41,
                        "https://unsplash.com/photos/abcd", "https://unsplash.com/photos/the%20text", "https://unsplash.com/photos/exampleid/"],
    ("photo", "profile"): [f"https://unsplash.com/@averyexample/{HIDDEN_TEXT}", "https://unsplash.com/@" + "a" * 61,
                           "https://unsplash.com/@the%20text", "https://unsplash.com/@"],
    ("piece", "url"): [f"https://www.jamendo.com/track/1000001/{HIDDEN_TEXT}", f"https://www.jamendo.com/{HIDDEN_TEXT}"],
    ("recording", "address"): [f"https://prod-1.storage.jamendo.com/{HIDDEN_TEXT}?trackid=1000001&format=mp32",
                               f"https://prod-1.storage.jamendo.com/?trackid=1000001&format={HIDDEN_TEXT}",
                               "https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32&from=" + "a" * 201],
}


@pytest.mark.parametrize("path", list(INSIDE_VALUES))
def test_a_text_inside_an_address_is_refused_by_the_join_and_the_export(path, tmp_path, capsys, monkeypatch):
    night = listen_record()
    root = make_root(tmp_path)
    field = {"page": "artwork_url", "profile": "unsplash_profile_url"}.get(path[1])
    for value in INSIDE_VALUES[path]:
        files = {**listen_files(), RECORD_PATH: json.dumps(changed(night, path, value))}
        assert check(root / "tree", files, piece=False) == {DAY: "wrong_file"}, value
        if path == ("photo", "src"):
            assert handover.join(DAY, store_with({**half_of(), "src": value}), root) == "record_refused", value
        elif field:
            change_entry(root, **{field: value})
            assert handover.join(DAY, store_with(), root) == "record_refused", value


def test_the_photograph_s_mark_is_the_one_of_a_lookup_by_id_and_never_holds_search_words(tmp_path):
    """Unsplash asks that its mark (ixid) stays in the address. The mark of a search holds the words that were searched for;
    our address comes from a lookup by the photograph's id, whose mark holds none. A mark with the word "search" is refused."""
    assert check(tmp_path, listen_files(photo={**listen_record()["photo"], "src": f"{PHOTO}?ixid={IXID}"})) == {}
    searched = f"{PHOTO}?ixid={mark_of('3|0000|0|1|search|7|lantern||0')}"
    assert check(tmp_path, listen_files(photo={**listen_record()["photo"], "src": searched})) == {DAY: "wrong_file"}


@pytest.mark.parametrize("hidden", [chr(code) for code in (0x200B, 0x200C, 0x200D, 0x2060, 0xAD, 0xFEFF, 0xFE00, 0xFE0F, 0xE0100, 0xE0041, 0x34F, 0x3164, 0x2800, 0xA0, 0x2009, 0x3000)] + ["  "])
def test_an_invisible_character_or_another_space_in_any_text_is_refused(hidden, tmp_path):
    for path in FREE_TEXT:
        assert check(tmp_path, {**listen_files(), RECORD_PATH: json.dumps(changed(listen_record(), path, "Ave" + hidden + "ry"))}, piece=False) == {DAY: "wrong_file"}, path


def test_digits_and_the_order_of_the_keys_carry_nothing_into_the_export(accepted_bytes):
    night = listen_record()
    noisy = changed(night, ("height",), night["height"] + 0.00001234567)
    turned = json.loads(json.dumps(noisy), object_pairs_hook=lambda pairs: dict(reversed(pairs)))
    assert accepted_bytes(json.dumps(night)) == accepted_bytes(json.dumps(turned, indent=9))


@pytest.fixture
def accepted_bytes(tmp_path):
    def written(text):
        inventory = tree(tmp_path, {**listen_files(), RECORD_PATH: text})
        assert export.check_listening_files(tmp_path, inventory, LATER) == {}
        export._write_checked(tmp_path, inventory)
        return (tmp_path / RECORD_PATH).read_bytes()
    return written


def test_a_text_at_the_end_of_a_picture_is_refused_unless_the_record_names_that_very_file(tmp_path, capsys, monkeypatch):
    text = MARK.encode()
    body = LIGHT[12:16] + struct.pack("<I", len(LIGHT) - 20 + len(text)) + LIGHT[20:] + text
    plate = b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body
    assert check(tmp_path, {**listen_files(), f"data/listen/{DAY}.webp": plate}) == {DAY: "wrong_file"}
    (tmp_path / "join").mkdir()
    root = make_root(tmp_path / "join")
    (root / "assets/daily_pulse_light.webp").write_bytes(plate)
    assert not join_and_look(root, store_with(), capsys, monkeypatch)
    # A picture still decodes with a text behind its last pixel. Only the checksum stops it, so a manifest and a record
    # that both name this file let it through: the edition makes its own plates, nobody hands them in.
    digest = hashlib.sha256(plate).hexdigest()
    files = listen_files(plates={**PLATES, "light": digest})
    assert check(tmp_path / "join", {**files, f"data/listen/{DAY}.webp": plate}) == {}


# What still passes, said openly: each line is a way for a text to reach the public record.
STILL_PASSES = {
    "a title": (("piece", "title"), "the text of a post"),
    "the photographer's name, on a night that the feed has dropped": (("photo", "name"), "the text of a post"),
    "the profile, on such a night": (("photo", "profile"), f"https://unsplash.com/@{HIDDEN_TEXT}"),
    "the photograph's id, on such a night": (("photo", "page"), f"https://unsplash.com/photos/{HIDDEN_TEXT}"),
    "the publication id, on such a night": (("publication_id",), "ab" * 10),
    "digits in the photograph's mark": (("photo", "src"), f"{PHOTO}?ixid={mark_of('3|' + '1' * 20)}"),
    "a joiner that the spelling may hold": (("piece", "maker"), "می" + chr(0x200C) + "خواهم"),
    "a colour": (("colours", "light", "bg"), "#fffffe"),
    "a number": (("height",), listen_record()["height"] + 0.0007),
    "Jamendo's own mark": (("recording", "address"), f"https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32&from={HIDDEN_TEXT}"),
}


@pytest.mark.parametrize("name", list(STILL_PASSES))
def test_what_still_passes_is_known(name, tmp_path):
    path, value = STILL_PASSES[name]
    assert check(tmp_path, {**listen_files(), RECORD_PATH: json.dumps(changed(listen_record(), path, value))}, piece=False) == {}
