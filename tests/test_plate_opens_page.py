"""The day's picture in the README opens the listening page of that same day, once the page was seen to answer."""
import json
from pathlib import Path
import re
import shutil

import pytest

from scripts.build_readme import build_all_readmes, check_all_readmes, render_profile_markdown
from scripts.validate_release_links import validate_release_bundle
from src.sound import listen_page
from src.zeitgeist import soundtrack
from src.zeitgeist.run_record import SWITCH_NAMES
from tests.listen_records import night

ROOT = Path(__file__).resolve().parents[1]
SWITCH = "ZEITGEIST_PLATE_OPENS_PAGE"
SLUG = "Siyuan-Zhu/Siyuan-Zhu"


@pytest.fixture
def profile(tmp_path, monkeypatch):
    """The repository's own published edition, with a listening page that was seen to answer."""
    for name in ("assets", "data", "config", "variants", "docs"):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ("README.md", "PROJECTS.md"):
        shutil.copy2(ROOT / name, tmp_path / name)
    shutil.rmtree(tmp_path / "data/listen", ignore_errors=True)
    edition = json.loads((tmp_path / "assets/pulse_manifest.json").read_text())
    record = {**night(date=edition["date"]), "publication_id": edition["publication_id"]}
    put(tmp_path, f"data/listen/{edition['date']}.json", record)
    put(tmp_path, soundtrack.LIVE_PATH, soundtrack.live_record(edition["date"], edition["publication_id"]))
    monkeypatch.setenv(SWITCH, "1")
    return tmp_path, edition


def put(root, path, content):
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_bytes(soundtrack.public_json(content))


def page(root, **kw):
    return render_profile_markdown(root, repo_slug=SLUG, write_assets=False, **kw)


def today(root, monkeypatch, **kw):
    """What the README is without the switch."""
    with monkeypatch.context() as patch:
        patch.delenv(SWITCH)
        return page(root, **kw)


def plate_of(text):
    return re.search(r'<img src="[^"]*daily_pulse_light[^>]*><img src="[^"]*daily_pulse_dark[^>]*>', text)[0]


@pytest.mark.parametrize("kw", [{}, {"variant": "fpa-analytics", "asset_prefix": "../assets"}])
def test_the_picture_opens_the_page_of_its_own_day_and_nothing_else_changes(profile, monkeypatch, kw):
    root, edition = profile
    before, after = today(root, monkeypatch, **kw), page(root, **kw)
    plate = plate_of(before)
    assert plate.count("<img ") == plate.count(' alt="') == 2 and before.count(plate) == 1
    link = f'<a href="https://readmeproject.app/{edition["date"]}/">{plate}</a>'
    assert after == before.replace(plate, link)


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_without_the_switch_the_readme_is_as_it_was(profile, monkeypatch, value):
    root, _ = profile
    before = today(root, monkeypatch)
    monkeypatch.delenv(SWITCH) if value is None else monkeypatch.setenv(SWITCH, value)
    assert page(root) == before and "readmeproject" not in before


def lost_upload(root, day):
    (root / soundtrack.LIVE_PATH).unlink()


def yesterdays_page(root, day):
    put(root, soundtrack.LIVE_PATH, {**soundtrack.live_record(day, "0" * 20), "date": "2026-10-01"})


def another_edition_of_the_day(root, day):
    put(root, soundtrack.LIVE_PATH, soundtrack.live_record(day, "0" * 20))


def page_of_another_edition(root, day):
    put(root, f"data/listen/{day}.json", night(date=day))


def page_taken_down(root, day):
    (root / f"data/listen/{day}.json").unlink()


def without_music(root, day):
    path = root / f"data/listen/{day}.json"
    put(root, f"data/listen/{day}.json", {**json.loads(path.read_text()), "piece": None, "recording": None})


def one_key_more(root, day):
    path = root / soundtrack.LIVE_PATH
    put(root, soundtrack.LIVE_PATH, {**json.loads(path.read_text()), "url": "https://example.com/"})


def not_json(root, day):
    (root / soundtrack.LIVE_PATH).write_text("{")


def a_list(root, day):
    put(root, f"data/listen/{day}.json", [])


def too_large(root, day):
    (root / soundtrack.LIVE_PATH).write_text(" " * 20000 + "{}")


def a_folder(root, day):
    (root / soundtrack.LIVE_PATH).unlink()
    (root / soundtrack.LIVE_PATH).mkdir()


@pytest.mark.parametrize("change", [
    lost_upload, yesterdays_page, another_edition_of_the_day, page_of_another_edition, page_taken_down, without_music,
    one_key_more, not_json, a_list, too_large, a_folder], ids=lambda change: change.__name__)
def test_no_link_when_the_page_of_this_edition_is_not_known_to_be_there(profile, monkeypatch, change):
    root, edition = profile
    assert page(root) != today(root, monkeypatch)
    change(root, edition["date"])
    assert page(root) == today(root, monkeypatch)


def test_every_readme_is_built_checked_and_accepted_with_the_link(profile, monkeypatch):
    root, edition = profile
    build_all_readmes(root, repo_slug=SLUG)
    assert check_all_readmes(root, repo_slug=SLUG)
    texts = [path.read_text() for path in (root / "README.md", *sorted((root / "variants").glob("README*.md")))]
    assert len(texts) == 9 and all(text.count(f'<a href="{listen_page.SITE}/{edition["date"]}/">') == 1 for text in texts)
    linked = validate_release_bundle(root, SLUG)["errors"]
    monkeypatch.delenv(SWITCH)
    assert not check_all_readmes(root, repo_slug=SLUG)
    build_all_readmes(root, repo_slug=SLUG)
    assert linked == validate_release_bundle(root, SLUG)["errors"]


def test_every_step_that_may_write_the_readme_has_the_switch():
    assert SWITCH in SWITCH_NAMES
    line = f"{SWITCH}: " + "$" + "{{ vars." + SWITCH + " || '0' }}"
    for name in ("daily_zeitgeist", "community_game_move", "mobile_interject", "private_run", "comparison_run"):
        lines = [text.strip() for text in (ROOT / f".github/workflows/{name}.yml").read_text().splitlines()]
        steps = [number for number, text in enumerate(lines) if text.startswith("COMMUNITY_GAME_ENABLED: ")]
        assert steps and [lines[number + 1] for number in steps] == [line] * len(steps), name
