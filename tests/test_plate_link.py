"""The README plate opens that night's page: one link around one picture, GitHub's theme picks the plate (David, 20 Dec, mockup-1220-a1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.editorial_typography import picture
from src.site_publish.listening_page import plate_link, plate_title
from scripts.check_readme_render import plate_faults

ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-12-20"
URL = "https://readmeproject.app/2026-12-20/"
FIELD = {"date": DAY, "verified_at": "2026-12-20T14:00:00+00:00"}
GITHUB = (ROOT / "tests/fixtures/github_render_plate_link.html").read_text(encoding="utf-8")
ALT = "Commensality — Making room together around a winter table."
APPROVED = ('<a href="https://readmeproject.app/2026-12-20/" title="Commensality · 20 December 2026"><picture>'
            '<source media="(prefers-color-scheme: dark)" srcset="./assets/daily_pulse_dark.webp?v=2026-12-20-dcfb7527">'
            '<img src="./assets/daily_pulse_light.webp?v=2026-12-20-dcfb7527" width="100%" alt="' + ALT + '"></picture></a>')


def test_the_linked_plate_is_the_approved_markup_word_for_word():
    made = picture("daily_pulse", "./assets", ALT, width="100%", version="2026-12-20-dcfb7527",
                   opens=URL, title="Commensality · 20 December 2026")
    assert made == APPROVED


def test_without_a_page_the_plate_stays_as_it_is_today():
    made = picture("daily_pulse", "./assets", ALT, width="100%", version="v1")
    assert made == ('<img src="./assets/daily_pulse_light.webp?v=v1#gh-light-mode-only" width="100%" alt="' + ALT + '">'
                    '<img src="./assets/daily_pulse_dark.webp?v=v1#gh-dark-mode-only" width="100%" alt="' + ALT + '">')


def test_quotes_in_the_title_or_alt_cannot_break_out_of_the_attribute():
    made = picture("daily_pulse", "./assets", 'a "b" <c>', version="v", opens=URL, title='x" onmouseover="y')
    assert 'title="x&quot; onmouseover=&quot;y"' in made and 'alt="a &quot;b&quot; &lt;c&gt;"' in made


def test_the_title_is_the_word_and_the_date_written_out():
    assert plate_title("Commensality", "2026-12-20") == "Commensality · 20 December 2026"
    assert plate_title("Thaw", "2027-01-01") == "Thaw · 1 January 2027"


def test_the_link_is_the_clean_night_address_only_for_the_edition_shown():
    assert plate_link(FIELD, DAY) == URL
    assert plate_link(FIELD, "2026-12-21") is None
    assert plate_link(None, DAY) is None
    assert plate_link({"date": DAY}, DAY) is None
    assert plate_link({**FIELD, "extra": 1}, DAY) is None
    assert plate_link({"date": "2026-13-40", "verified_at": FIELD["verified_at"]}, "2026-13-40") is None


def test_githubs_own_rendering_of_the_approved_markup_passes():
    assert plate_faults(GITHUB, DAY) == []


@pytest.mark.parametrize("broken, fault", [
    (GITHUB.replace('<a href="https://readmeproject.app/2026-12-20/" title="Commensality · 20 December 2026" rel="nofollow">', "").replace("</a>", ""), "no link"),
    (GITHUB.replace("https://readmeproject.app/2026-12-20/", "https://readmeproject.app/2026-12-19/"), "no link"),
    (GITHUB.replace("https://readmeproject.app/2026-12-20/", "https://readmeproject.app/2026-12-20/#gh-dark-mode-only"), "no link"),
    (GITHUB.replace(' title="Commensality · 20 December 2026"', ""), "title"),
    (GITHUB.replace("<picture>", "").replace("</picture>", ""), "picture"),
    (GITHUB.replace('<source media="(prefers-color-scheme: dark)" srcset="./assets/daily_pulse_dark.webp?v=2026-12-20-dcfb7527">', ""), "dark"),
    (GITHUB.replace(' alt="' + ALT + '"', ""), "alt"),
    (GITHUB.replace('src="./assets/daily_pulse_light.webp?v=2026-12-20-dcfb7527"', 'src="./assets/daily_pulse_light.webp?v=other"'), "version"),
])
def test_a_rendering_that_lost_any_part_is_refused(broken, fault):
    faults = plate_faults(broken, DAY)
    assert faults and any(fault in f for f in faults), faults


def test_the_credit_line_carries_no_listen_word_any_more():
    text = (ROOT / "scripts/build_readme.py").read_text(encoding="utf-8")
    assert "listening_link_html" not in text and "LISTEN_WORD" not in (ROOT / "src/site_publish/listening_page.py").read_text(encoding="utf-8")


def test_with_if_linked_a_readme_without_the_night_s_link_is_not_sent(tmp_path, capsys):
    from scripts import check_readme_render
    readme = tmp_path / "README.md"
    readme.write_text("<p>no plate link tonight</p>", encoding="utf-8")
    sent = []
    assert check_readme_render.main([DAY, str(readme), "--if-linked"], fetch=lambda *a: sent.append(a) or "") == 0
    assert sent == [] and "nothing to check" in capsys.readouterr().out


def test_a_linked_readme_is_sent_and_githubs_answer_decides(tmp_path, capsys):
    from scripts import check_readme_render
    readme = tmp_path / "README.md"
    readme.write_text(APPROVED, encoding="utf-8")
    assert check_readme_render.main([DAY, str(readme), "--if-linked"], fetch=lambda text, token, repo: GITHUB) == 0
    assert check_readme_render.main([DAY, str(readme), "--if-linked"], fetch=lambda text, token, repo: GITHUB.replace("<picture>", "")) == 1
    assert "holds no picture" in capsys.readouterr().out


def test_no_answer_from_github_is_red_not_a_pass(tmp_path, capsys):
    from scripts import check_readme_render
    readme = tmp_path / "README.md"
    readme.write_text(APPROVED, encoding="utf-8")
    def down(*args):
        raise OSError("down")
    assert check_readme_render.main([DAY, str(readme)], fetch=down) == 1
    assert "did not render" in capsys.readouterr().out


def test_the_workflow_hands_the_date_through_the_environment(tmp_path, monkeypatch, capsys):
    from scripts import check_readme_render
    readme = tmp_path / "README.md"
    readme.write_text(APPROVED, encoding="utf-8")
    monkeypatch.setenv("NIGHT_CHECKED", DAY)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(check_readme_render, "REPO_ROOT", tmp_path)
    assert check_readme_render.main(["--if-linked"], fetch=lambda text, token, repo: GITHUB) == 0
    assert DAY in capsys.readouterr().out


def test_a_bad_date_is_a_red_line_not_a_traceback(tmp_path, capsys):
    from scripts import check_readme_render
    readme = tmp_path / "README.md"
    readme.write_text(APPROVED, encoding="utf-8")
    assert check_readme_render.main(["-", str(readme), "--if-linked"], fetch=lambda *a: GITHUB) == 1
    assert "not a date" in capsys.readouterr().out
