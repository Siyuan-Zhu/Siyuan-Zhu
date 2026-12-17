"""The optional music line: file validation, loading and markup."""
import copy
import json
from html.parser import HTMLParser
from pathlib import Path

import pytest

from src.zeitgeist import soundtrack
from src.zeitgeist.soundtrack import SOUNDTRACK_PATH, line_html, load_piece, validate_piece

ROOT = Path(__file__).resolve().parents[1]

PIECE = {
    "schema_version": 1,
    "date": "2026-12-16",
    "word": "Gaudete",
    "title": "Winter Morning",
    "maker": "A. Composer",
    "licence": "CC BY 4.0",
    "licence_url": "https://creativecommons.org/licenses/by/4.0/",
    "source": "Jamendo",
    "url": "https://www.jamendo.com/track/1",
}

LICENCES = {
    "CC0 1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "Public Domain Mark 1.0": "https://creativecommons.org/publicdomain/mark/1.0/",
    "CC BY 3.0": "https://creativecommons.org/licenses/by/3.0/",
    "CC BY 4.0": "https://creativecommons.org/licenses/by/4.0/",
}

HIDDEN = {
    "bell": chr(7), "newline": chr(10), "carriage return": chr(13), "tab": chr(9), "nul": chr(0),
    "next line": chr(0x85), "line separator": chr(0x2028), "paragraph separator": chr(0x2029),
    "embedding": chr(0x202A), "override": chr(0x202E), "isolate": chr(0x2066),
    "pop isolate": chr(0x2069), "lone surrogate": chr(0xD800),
}


def piece(**changes):
    value = copy.deepcopy(PIECE)
    value.update(changes)
    return value


def write(root, payload):
    path = Path(root) / SOUNDTRACK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, bytes):
        path.write_bytes(payload)
    else:
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def bad_payloads():
    cases = {
        "not an object": ["x"],
        "extra key": {**PIECE, "note": "x"},
        "unknown licence": piece(licence="CC BY-SA 4.0"),
        "licence link of another licence": piece(licence_url=LICENCES["CC0 1.0"]),
        "licence link over http": piece(licence_url="http://creativecommons.org/licenses/by/4.0/"),
        "licence link on another host": piece(licence_url="https://example.org/licenses/by/4.0/"),
        "wrong host": piece(url="https://example.com/track/1"),
        "look-alike host": piece(url="https://www.jamendo.com.example.com/track/1"),
        "http link": piece(url="http://www.jamendo.com/track/1"),
        "user in link": piece(url="https://me@www.jamendo.com/track/1"),
        "port in link": piece(url="https://www.jamendo.com:8443/track/1"),
        "fragment in link": piece(url="https://www.jamendo.com/track/1#t=30"),
        "empty fragment in link": piece(url="https://www.jamendo.com/track/1#"),
        "space in link": piece(url="https://www.jamendo.com/track/ 1"),
        "bad date": piece(date="2026-13-40"),
        "date with time": piece(date="2026-12-16T00:00:00"),
        "overlong title": piece(title="t" * 121),
        "overlong maker": piece(maker="m" * 121),
        "overlong source": piece(source="s" * 301),
        "overlong link": piece(url="https://www.jamendo.com/" + "a" * 300),
        "wrong schema version": piece(schema_version=2),
        "boolean schema version": piece(schema_version=True),
        "number as title": piece(title=5),
        "null title": piece(title=None),
        "empty title": piece(title=""),
        "leading space": piece(title=" Winter Morning"),
        "trailing space": piece(maker="A. Composer "),
    }
    for key in PIECE:
        cases["missing " + key] = {k: v for k, v in PIECE.items() if k != key}
    for name, char in HIDDEN.items():
        cases["title with " + name] = piece(title="Win" + char + "ter")
        cases["word with " + name] = piece(word="Gau" + char + "dete")
    return cases


BAD = bad_payloads()


def test_a_valid_piece_passes_and_every_licence_has_its_own_link():
    assert validate_piece(PIECE) == PIECE
    for licence, url in LICENCES.items():
        assert validate_piece(piece(licence=licence, licence_url=url))["licence"] == licence
    for host in ("www.jamendo.com", "archive.org", "freemusicarchive.org", "commons.wikimedia.org", "musopen.org"):
        validate_piece(piece(url="https://" + host + "/x?a=1&b=2"))


def test_title_and_maker_may_be_120_characters_and_the_rest_300():
    validate_piece(piece(title="t" * 120, maker="я" * 120, source="s" * 300))


@pytest.mark.parametrize("name", list(BAD))
def test_a_damaged_piece_is_refused_and_not_shown(name, tmp_path, capsys):
    with pytest.raises(ValueError):
        validate_piece(BAD[name])
    # A lone surrogate cannot be written as UTF-8, so it travels as an escape.
    write(tmp_path, json.dumps(BAD[name]))
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().out == "[soundtrack] ignored: invalid\n"


@pytest.mark.parametrize("raw", [b"{", b"", bytes([255, 254]) + b"{}", b"[" * 5000 + b"]" * 5000, b"[" * 200000, b"null", b"\x00" * 10])
def test_damaged_json_gives_no_piece_and_no_exception(raw, tmp_path, capsys):
    write(tmp_path, raw)
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().out == "[soundtrack] ignored: invalid\n"


def test_a_file_that_is_too_large_is_ignored(tmp_path, capsys):
    write(tmp_path, json.dumps(PIECE) + " " * 200000)
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().out == "[soundtrack] ignored: invalid\n"


def test_a_directory_in_place_of_the_file_is_ignored(tmp_path, capsys):
    (tmp_path / SOUNDTRACK_PATH).mkdir(parents=True)
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().out == "[soundtrack] ignored: invalid\n"


def test_no_file_gives_none_and_prints_nothing(tmp_path, capsys):
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().out == ""


def test_the_piece_loads_for_its_own_edition_and_the_word_ignores_case(tmp_path, capsys):
    write(tmp_path, PIECE)
    for word in ("Gaudete", "GAUDETE", "gaudete"):
        assert load_piece(tmp_path, "2026-12-16", word) == PIECE
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("date,word", [("2026-12-15", "Gaudete"), ("2026-12-16", "Other")])
def test_another_edition_gets_no_line(date, word, tmp_path, capsys):
    write(tmp_path, PIECE)
    assert load_piece(tmp_path, date, word) is None
    assert capsys.readouterr().out == "[soundtrack] ignored: other edition\n"


def test_messages_hold_no_value_from_the_file(tmp_path, capsys):
    secret = "Zq9-unmistakable"
    write(tmp_path, piece(title=secret, maker=secret, url="https://www.jamendo.com/" + secret))
    load_piece(tmp_path, "2026-12-16", "Another")
    other = capsys.readouterr().out
    write(tmp_path, piece(title=secret, maker=secret, url="http://www.jamendo.com/" + secret))
    load_piece(tmp_path, "2026-12-16", "Gaudete")
    invalid = capsys.readouterr().out
    assert other == "[soundtrack] ignored: other edition\n"
    assert invalid == "[soundtrack] ignored: invalid\n"


def test_loading_names_the_errors_it_catches():
    source = Path(soundtrack.__file__).read_text(encoding="utf-8")
    assert "except:" not in source and "except Exception" not in source


class _Line(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.text, self.italic = [], "", ""
        self._in_i = False

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs)["href"])
        if tag == "i":
            self._in_i = True

    def handle_endtag(self, tag):
        if tag == "i":
            self._in_i = False

    def handle_data(self, data):
        self.text += data
        if self._in_i:
            self.italic += data


def test_the_line_names_the_piece_its_maker_and_its_licence():
    parsed = _Line()
    parsed.feed(line_html(PIECE))
    assert parsed.text == "Music: Winter Morning by A. Composer, CC BY 4.0"
    assert parsed.italic == "Winter Morning"
    assert parsed.links == [PIECE["url"], PIECE["licence_url"]]


def test_every_value_is_escaped_and_shows_correctly():
    hostile = piece(
        title='<b>"Q" & \'x\'</b>',
        maker="Пётр Чайковский",
        url="https://archive.org/details/a?x=1&y=<2>",
    )
    markup = line_html(hostile)
    assert "<b>" not in markup and "<2>" not in markup
    assert markup.count("<a ") == 2 and markup.count("<i>") == 1
    parsed = _Line()
    parsed.feed(markup)
    assert parsed.italic == '<b>"Q" & \'x\'</b>'
    assert parsed.text.endswith("by Пётр Чайковский, CC BY 4.0")
    assert parsed.links[0] == hostile["url"]


def test_a_committed_soundtrack_file_validates():
    path = ROOT / SOUNDTRACK_PATH
    if path.exists():
        validate_piece(json.loads(path.read_text(encoding="utf-8")))
