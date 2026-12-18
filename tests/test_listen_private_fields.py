"""A private field planted in every input of the listening page never reaches a public file, an answer or a printed line."""
import copy
import json
import struct

import pytest

from scripts import write_listen_record
from src.sound import handover
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH, is_webp
from tests import listen_records
from tests.test_listen_export import check, listen_files, listen_record, recording
from tests.test_listen_handover import DAY, LIGHT, FakeStore, bind_plates, document, half_of, make_root, store_with

MARK = "planted private text"
RECORD_PATH = f"data/listen/{DAY}.json"
# The only places where the page shows a text of somebody else's, so any text passes there: no check can know better.
FREE_TEXT = {("alt",), ("photo", "name"), ("piece", "title"), ("piece", "maker")}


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
    monkeypatch.setattr(write_listen_record, "ROOT", root)
    write_listen_record.main([DAY], store)
    printed = capsys.readouterr()
    answer = handover.join(DAY, store, root)
    folder = root / "data/listen"
    files = b"".join(path.name.encode() + path.read_bytes() for path in folder.iterdir()) if folder.exists() else b""
    return MARK in printed.out + printed.err + str(answer) + str(getattr(answer, "removed", "")) or MARK.encode() in files


@pytest.mark.parametrize("template", ["S1_PLATE", "S1_FRAME"])
def test_no_place_of_the_half_lets_a_private_field_through(template, tmp_path, capsys, monkeypatch):
    root, half = make_root(tmp_path, template), half_of(template)
    for path in objects(half):
        assert not join_and_look(root, store_with(changed(half, (*path, "planted"), MARK)), capsys, monkeypatch), path
        assert not join_and_look(root, store_with(changed(half, (*path, MARK), 1)), capsys, monkeypatch), path
    passed = {path for path in places(half) if join_and_look(root, store_with(changed(half, path, MARK)), capsys, monkeypatch)}
    assert passed == {path for path in FREE_TEXT if path[0] in half}
    for path in places(half):
        for wrapped in ({"planted": MARK}, [MARK]):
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
    feed = {"entries": [{"date": DAY, "publication_id": document(None)["publication_id"], "planted": MARK}], "planted": MARK}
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
    night = {**listen_records.night(template, DAY), "publication_id": "0123456789abcdef0123"}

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
