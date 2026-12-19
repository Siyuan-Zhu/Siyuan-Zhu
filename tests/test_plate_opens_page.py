"""The day's picture in the README opens the front page of the site, while the site was seen to show that same day."""
import json
from pathlib import Path
import shutil

import pytest

from scripts import build_readme
from scripts.build_readme import build_all_readmes, check_all_readmes, render_profile_markdown
from scripts.validate_release_links import validate_release_bundle
from src.sound import listen_page
from src.zeitgeist import soundtrack
from tests.listen_records import night

ROOT = Path(__file__).resolve().parents[1]
SLUG = "Siyuan-Zhu/Siyuan-Zhu"


@pytest.fixture
def profile(tmp_path):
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
    return tmp_path, edition


def put(root, path, content):
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_bytes(soundtrack.public_json(content))


def page(root, **kw):
    return render_profile_markdown(root, repo_slug=SLUG, write_assets=False, **kw)


def today(root, monkeypatch, **kw):
    """What the README is when no page is known."""
    with monkeypatch.context() as patch:
        patch.setattr(build_readme, "live_page", lambda *_: None)
        return page(root, **kw)


@pytest.mark.parametrize("kw", [{}, {"variant": "fpa-analytics", "asset_prefix": "../assets"}])
def test_each_picture_opens_the_site_and_nothing_else_changes(profile, monkeypatch, kw):
    """GitHub shows one theme by hiding each link that ends in the other theme's mark, so each picture has its own link."""
    root, edition = profile
    expected = before = today(root, monkeypatch, **kw)
    assert "readmeproject" not in before
    for theme in ("light", "dark"):
        start = before.index(f'<img src="{kw.get("asset_prefix", "./assets")}/daily_pulse_{theme}.webp')
        image = before[start:before.index(">", start) + 1]
        assert f'#gh-{theme}-mode-only"' in image and ' alt="' in image and before.count(image) == 1
        address = f"https://readmeproject.app/#gh-{theme}-mode-only"
        expected = expected.replace(image, f'<a href="{address}" title="Open this day’s page">{image}</a>')
    assert page(root, **kw) == expected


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
    lost_upload, yesterdays_page, another_edition_of_the_day, page_of_another_edition, page_taken_down,
    one_key_more, not_json, a_list, too_large, a_folder], ids=lambda change: change.__name__)
def test_no_link_when_the_page_of_this_edition_is_not_known_to_be_there(profile, monkeypatch, change):
    root, edition = profile
    assert page(root) != today(root, monkeypatch)
    change(root, edition["date"])
    assert page(root) == today(root, monkeypatch)


def test_a_night_without_music_has_the_same_link(profile):
    root, edition = profile
    with_music, path = page(root), f"data/listen/{edition['date']}.json"
    put(root, path, {**json.loads((root / path).read_text()), "piece": None, "recording": None})
    assert page(root) == with_music


def test_every_readme_is_built_checked_and_accepted_with_the_link(profile):
    root, edition = profile
    build_all_readmes(root, repo_slug=SLUG)
    assert check_all_readmes(root, repo_slug=SLUG)
    texts = [path.read_text() for path in (root / "README.md", *sorted((root / "variants").glob("README*.md")))]
    assert len(texts) == 9 and all(text.count(f'<a href="{listen_page.SITE}/#gh-') == 2 for text in texts)
    linked = validate_release_bundle(root, SLUG)["errors"]
    lost_upload(root, edition["date"])
    assert not check_all_readmes(root, repo_slug=SLUG)
    build_all_readmes(root, repo_slug=SLUG)
    assert linked == validate_release_bundle(root, SLUG)["errors"]
