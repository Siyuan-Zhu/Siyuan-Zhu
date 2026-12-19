"""The optional music line: file validation, loading, markup, pages and export."""
import copy
import json
import os
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import build_readme
from scripts import export_public_release as export
from scripts.refresh_daily_digest import publication_due
from src.state_store import JsonFileStateStore, compute_voter_hmac
from src.zeitgeist.publication import verify_current_pulse, verify_publication_bundle, write_publication_manifest
from src.zeitgeist.publication_commit import PublicationWorkspace, publish_bundle
from src.zeitgeist.soundtrack import SOUNDTRACK_PATH, load_piece, validate_piece
from tests import test_public_export

# The export fixtures, shared with the public export tests.
accepted = test_public_export.accepted
perform = test_public_export.perform
source_checkout = test_public_export.source_checkout

ROOT = Path(__file__).resolve().parents[1]

PIECE = {
    "schema_version": 1,
    "date": "2026-12-16",
    "word": "Gaudete",
    "title": "Winter Morning",
    "credit": "by",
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

PAGES_OF_PIECES = {
    "https://www.jamendo.com/track/1000001": "Jamendo",
    "https://commons.wikimedia.org/wiki/File:Sample_Piece_(1).ogg": "Wikimedia Commons",
}

HIDDEN = {
    "bell": chr(7), "newline": chr(10), "carriage return": chr(13), "tab": chr(9), "nul": chr(0),
    "next line": chr(0x85), "line separator": chr(0x2028), "paragraph separator": chr(0x2029),
    "embedding": chr(0x202A), "override": chr(0x202E), "isolate": chr(0x2066),
    "zero width space": chr(0x200B), "joiner between latin letters": chr(0x200D), "variation selector": chr(0xFE0F),
    "tag letter": chr(0xE0041), "blank filler": chr(0x3164),
    "pop isolate": chr(0x2069), "left mark": chr(0x200E), "right mark": chr(0x200F), "arabic mark": chr(0x061C), "lone surrogate": chr(0xD800),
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
        "page of another archive": piece(url="https://archive.org/details/sample", source="Internet Archive"),
        "another page of wikimedia": piece(url="https://commons.wikimedia.org/wiki/Sample", source="Wikimedia Commons"),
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
        "source that is not the linked site": piece(source="Internet Archive"),
        "unknown credit": piece(credit="feat."),
        "unlisted music site": piece(url="https://musopen.org/music/1"),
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
    for url, source in PAGES_OF_PIECES.items():
        validate_piece(piece(url=url, source=source))
        for ending in ("?client_id=abc", "?", "/the-text-of-a-post", "#x"):
            with pytest.raises(ValueError):
                validate_piece(piece(url=url + ending, source=source))


def test_other_spaces_in_a_title_or_a_maker_become_one_plain_space():
    read = validate_piece(piece(title="Winter" + chr(0xA0) + "Morning", maker="A.  Composer"))
    assert (read["title"], read["maker"]) == ("Winter Morning", "A. Composer")


def test_a_file_that_names_a_key_twice_is_not_shown(tmp_path):
    text = json.dumps(PIECE)
    assert '"title": ' in text
    write(tmp_path, text.replace('"title": ', '"title": "the text of a post", "title": '))
    assert load_piece(tmp_path, PIECE["date"], PIECE["word"]) is None
    write(tmp_path, text)
    assert load_piece(tmp_path, PIECE["date"], PIECE["word"]) == PIECE


INVISIBLE = {"zero width space": chr(0x200B), "soft hyphen": chr(0xAD), "tag letter": chr(0xE0041)}


@pytest.mark.parametrize("field", ["title", "maker"])
@pytest.mark.parametrize("char", list(INVISIBLE.values()), ids=list(INVISIBLE))
def test_a_title_or_maker_with_an_invisible_character_is_refused(field, char):
    with pytest.raises(ValueError):
        validate_piece(piece(**{field: "Win" + char + "ter"}))


def test_title_and_maker_may_be_120_characters():
    validate_piece(piece(title="t" * 120, maker="я" * 120))


@pytest.mark.parametrize("name", list(BAD))
def test_a_damaged_piece_is_refused_and_not_shown(name, tmp_path, capsys):
    with pytest.raises(ValueError):
        validate_piece(BAD[name])
    # A lone surrogate cannot be written as UTF-8, so it travels as an escape.
    write(tmp_path, json.dumps(BAD[name]))
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().err == "[soundtrack] ignored: invalid\n"


@pytest.mark.parametrize("raw", [b"{", b"", bytes([255, 254]) + b"{}", b"[" * 16000, b"null", b"\x00" * 10])
def test_damaged_json_gives_no_piece_and_no_exception(raw, tmp_path, capsys):
    write(tmp_path, raw)
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().err == "[soundtrack] ignored: invalid\n"


def test_a_file_that_is_too_large_is_ignored(tmp_path, capsys):
    write(tmp_path, json.dumps(PIECE) + " " * 200000)
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().err == "[soundtrack] ignored: invalid\n"


def test_a_directory_in_place_of_the_file_is_ignored(tmp_path, capsys):
    (tmp_path / SOUNDTRACK_PATH).mkdir(parents=True)
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    assert capsys.readouterr().err == "[soundtrack] ignored: invalid\n"


def test_no_file_gives_none_and_prints_nothing(tmp_path, capsys):
    assert load_piece(tmp_path, "2026-12-16", "Gaudete") is None
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_the_piece_loads_for_its_own_edition_and_the_word_ignores_case(tmp_path, capsys):
    write(tmp_path, PIECE)
    for word in ("Gaudete", "GAUDETE", "gaudete"):
        assert load_piece(tmp_path, "2026-12-16", word) == PIECE
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


@pytest.mark.parametrize("date,word", [("2026-12-15", "Gaudete"), ("2026-12-16", "Other")])
def test_another_edition_gets_no_line(date, word, tmp_path, capsys):
    write(tmp_path, PIECE)
    assert load_piece(tmp_path, date, word) is None
    assert capsys.readouterr().err == ""


def test_a_committed_soundtrack_file_validates():
    path = ROOT / SOUNDTRACK_PATH
    if path.exists():
        validate_piece(json.loads(path.read_text(encoding="utf-8")))


# Rendering

PAGES = ["README.md"] + [
    "variants/" + path.name for path in sorted((ROOT / "variants").glob("*.md"))
]


@pytest.fixture(scope="module")
def pristine(tmp_path_factory):
    root = tmp_path_factory.mktemp("edition")
    for name in ("assets", "data", "config", "variants"):
        shutil.copytree(ROOT / name, root / name)
    shutil.copy2(ROOT / "README.md", root / "README.md")
    soundtrack_file = root / SOUNDTRACK_PATH
    if soundtrack_file.exists():
        soundtrack_file.unlink()
    return root


@pytest.fixture
def root(pristine, tmp_path):
    edition = tmp_path / "edition"
    shutil.copytree(pristine, edition)
    return edition


def edition_piece(root, **changes):
    state = JsonFileStateStore(root).load_pulse_state()
    return piece(**{"date": str(state["date"])[:10], "word": str(state["word"]), **changes})


def committed(name):
    return (ROOT / name).read_bytes()


def test_without_a_file_every_page_is_the_committed_page(root):
    assert len(PAGES) == 9
    build_readme.build_all_readmes(root)
    assert build_readme.check_all_readmes(root)
    for name in PAGES:
        assert (root / name).read_bytes() == committed(name)


@pytest.mark.parametrize("changes", [{}, {"title": '<i>"Q"</i> & \'x\'', "maker": "Пётр Чайковский"}])
def test_a_matching_piece_leaves_every_page_byte_for_byte_the_same(changes, root):
    build_readme.build_all_readmes(root)
    before = pages(root)
    write(root, edition_piece(root, **changes))
    build_readme.build_all_readmes(root)
    assert pages(root) == before
    assert not any(b"Music" in page for page in before.values())
    assert build_readme.check_all_readmes(root)


@pytest.mark.parametrize("name", ["extra key", "http link"])
def test_a_damaged_file_leaves_the_page_unchanged_and_silent(name, root, capsys):
    plain = build_readme.render_profile_markdown(root, write_assets=False)
    write(root, json.dumps(BAD[name]))
    assert build_readme.render_profile_markdown(root, write_assets=False) == plain
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("change", [{"date": "2026-12-15"}, {"word": "Another"}])
def test_a_piece_for_another_edition_leaves_the_page_unchanged(change, root, capsys):
    plain = build_readme.render_profile_markdown(root, write_assets=False)
    write(root, edition_piece(root, **change))
    assert build_readme.render_profile_markdown(root, write_assets=False) == plain
    assert capsys.readouterr().err == ""


# Public export


def pin_piece(accepted, tmp_path, monkeypatch, payload):
    """Commit data/soundtrack.json into a copy of the source fixture and export from that."""
    bundle, plan, _ = accepted
    source = tmp_path / "pinned-source"
    shutil.copytree(export.ROOT, source)
    if payload is None:
        (source / SOUNDTRACK_PATH).unlink(missing_ok=True)
    else:
        write(source, payload)
    environment = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    command = ["git", "-C", str(source), "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
               "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    for args in (("add", "-A"), ("commit", "-qm", "Pin the source", "--allow-empty")):
        subprocess.run(command + list(args), env=environment, check=True, capture_output=True)
    head = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    monkeypatch.setattr(export, "ROOT", source)
    return lambda destination: export.export_release(
        source, head, bundle, plan, plan["plan_sha256"], destination
    )


def accepted_edition(accepted):
    state = json.loads((accepted[0] / "data/zeitgeist_state.json").read_text(encoding="utf-8"))
    return {"date": state["date"][:10], "word": state["word"]}


def test_a_valid_piece_is_exported_and_not_printed_in_the_public_pages(accepted, tmp_path, monkeypatch):
    value = piece(**accepted_edition(accepted))
    export_pinned = pin_piece(accepted, tmp_path, monkeypatch, value)
    report = export_pinned(tmp_path / "out")
    assert json.loads((tmp_path / "out" / SOUNDTRACK_PATH).read_text(encoding="utf-8")) == value
    assert {"data/" + p.name for p in (tmp_path / "out/data").iterdir()} == export.PUBLIC_JSON | {SOUNDTRACK_PATH}
    assert SOUNDTRACK_PATH in report["export_files"] and SOUNDTRACK_PATH in report["source_files"]
    names = ["README.md"] + ["variants/" + p.name for p in sorted((tmp_path / "out/variants").glob("*.md"))]
    assert len(names) == 9
    for name in names:
        assert "Music" not in (tmp_path / "out" / name).read_text(encoding="utf-8")


def test_a_piece_for_another_edition_is_exported_all_the_same(accepted, tmp_path, monkeypatch):
    value = piece(**{**accepted_edition(accepted), "word": "Another"})
    report = pin_piece(accepted, tmp_path, monkeypatch, value)(tmp_path / "out")
    assert SOUNDTRACK_PATH in report["export_files"]
    assert "Music: " not in (tmp_path / "out/README.md").read_text(encoding="utf-8")


def wrong_pieces():
    """Every damaged piece, and a good one with too many spaces or a private path, plain or written with escapes."""
    private = json.dumps(piece(title="/home/someone/track"))
    slash = chr(92) + "u002f"
    return {**{name: json.dumps(value) for name, value in BAD.items()}, "too large": json.dumps(PIECE) + " " * 20000,
            "private path": private, "private path with escapes": private.replace("/home/", slash + "home" + slash)}


@pytest.mark.parametrize("name", list(wrong_pieces()))
def test_a_wrong_piece_is_left_out_of_the_export(name, tmp_path):
    write(tmp_path, wrong_pieces()[name])
    assert export.check_listening_files(tmp_path, {SOUNDTRACK_PATH: {}}, {}) == {"piece": "wrong_file"}


def test_a_wrong_piece_never_stops_the_export(accepted, tmp_path, monkeypatch, capsys):
    report = pin_piece(accepted, tmp_path, monkeypatch, wrong_pieces()["private path"])(tmp_path / "out")
    assert SOUNDTRACK_PATH not in report["export_files"] and SOUNDTRACK_PATH not in report["source_files"]
    assert not (tmp_path / "out" / SOUNDTRACK_PATH).exists()
    assert capsys.readouterr().err == "left out piece file: wrong_file\n"


def test_the_spaces_and_the_order_of_a_piece_file_do_not_go_public(accepted, tmp_path, monkeypatch):
    value = piece(**accepted_edition(accepted))
    turned = json.dumps(dict(reversed(value.items())), indent=7) + " " * 90
    pin_piece(accepted, tmp_path, monkeypatch, turned)(tmp_path / "out")
    assert (tmp_path / "out" / SOUNDTRACK_PATH).read_text(encoding="utf-8") == json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def test_without_a_piece_the_export_has_no_soundtrack_file(accepted, tmp_path, monkeypatch):
    report = pin_piece(accepted, tmp_path, monkeypatch, None)(tmp_path / "out")
    assert SOUNDTRACK_PATH not in report["export_files"]
    assert not (tmp_path / "out" / SOUNDTRACK_PATH).exists()
    assert {"data/" + p.name for p in (tmp_path / "out/data").iterdir()} == export.PUBLIC_JSON
    assert "Music: " not in (tmp_path / "out/README.md").read_text(encoding="utf-8")


# A committed piece cannot stop the next edition


def pages(root):
    return {name: (root / name).read_bytes() for name in PAGES}


def test_a_committed_piece_leaves_the_publication_checks_green(root):
    write(root, edition_piece(root))
    build_readme.build_all_readmes(root)
    manifest = verify_publication_bundle(root, require_current_pulse=True)
    pulse = JsonFileStateStore(root).load_pulse_state()
    verify_current_pulse(pulse, manifest)
    store = SimpleNamespace(canonical_only=True, load_pulse_state=lambda: copy.deepcopy(pulse))
    published = date.fromisoformat(manifest["date"])
    assert publication_due(root, store, published) is False
    assert publication_due(root, store, published + timedelta(days=1)) is True


def stage_next_edition(root, workspace):
    """Publish a following edition into the workspace, as the nightly run does."""
    store = JsonFileStateStore(root)
    old = store.load_pulse_state()
    entry = copy.deepcopy(old["published_pulse"])
    new_date = (date.fromisoformat(entry["date"]) + timedelta(days=1)).isoformat()
    archive = "assets/pulse/" + new_date + ".webp"
    shutil.copy2(workspace.path / entry["fallback_webp_path"], workspace.path / archive)
    manifest = write_publication_manifest(
        workspace.path, date=new_date, word="Another", gloss=entry["gloss"],
        archetype=old["curatorial_archetype"], medium=entry["visual_medium"],
        archive_path=archive, media_provenance=entry.get("media_provenance"),
    )
    entry.update(
        date=new_date, word="Another", fallback_webp_path=archive,
        publication_id=manifest["publication_id"],
        published_at=new_date + "T08:00:00Z", updated_at=new_date + "T08:00:00Z",
    )
    analysis = {**old["analysis"], "date_iso": new_date, "word_of_the_day": "Another"}
    visual = {**old["visual_decision"], "word_of_the_day": "Another"}
    payload = {
        "date_iso": new_date, "publication_id": manifest["publication_id"],
        "analysis": analysis, "visual_decision": visual, "published_pulse": entry,
    }
    feed = json.loads((root / "data/pulse_feed.json").read_text(encoding="utf-8"))
    state = publish_bundle(store, payload, entry, expected=old, local_feed=feed, prepare=workspace.prepare)
    return state, new_date


def test_the_next_edition_is_published_after_a_piece_was_committed(root):
    write(root, edition_piece(root))
    build_readme.build_all_readmes(root)
    workspace = PublicationWorkspace(root)
    try:
        assert (workspace.path / SOUNDTRACK_PATH).exists()
        state, new_date = stage_next_edition(root, workspace)
        assert state["date"] == new_date
        for name in PAGES:
            page = (workspace.path / name).read_text(encoding="utf-8")
            assert "Another" in page and "Music: " not in page
        assert build_readme.check_all_readmes(workspace.path, state_store=JsonFileStateStore(workspace.path))
        workspace.install(state)
    finally:
        workspace.close()
    assert build_readme.check_all_readmes(root)
    manifest = verify_publication_bundle(root, require_current_pulse=True)
    pulse = JsonFileStateStore(root).load_pulse_state()
    store = SimpleNamespace(canonical_only=True, load_pulse_state=lambda: copy.deepcopy(pulse))
    assert publication_due(root, store, date.fromisoformat(manifest["date"])) is False
