"""The listening page: one night to HTML and style, and the folder that is uploaded."""
import functools
import hashlib
import http.server
from html import escape
from html.parser import HTMLParser
import json
import re
import struct
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
import zlib

from src.sound.edition import read_night
from src.sound.listen_page import ASSETS, SITE, TEMPLATE_KINDS, SealedFiles, TemplateFile, TemplateKind, _Addresses, _credits_html, build_site, fetch_over_the_network, main, night_css, night_html, sent_size
from tests import listen_records
from tests.listen_records import IXID, TEMPLATES

ALLOWED_HOSTS = {"", "readmeproject.app", "github.com", "images.unsplash.com", "unsplash.com", "www.jamendo.com",
                 "prod-1.storage.jamendo.com", "creativecommons.org"}


class Page(HTMLParser):
    """Every tag with its attributes, and the text of the page."""

    def __init__(self, html):
        super().__init__()
        self.tags, self.text = [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)

    def all(self, tag):
        return [attrs for name, attrs in self.tags if name == tag]

    def classed(self, name):
        return [attrs for _, attrs in self.tags if name in (attrs.get("class") or "").split()]


class Files(dict):
    def __missing__(self, name):
        return "/a/" + name


def page(record, dark_plate=True):
    return Page(night_html(read_night(record), Files(), dark_plate))


PLATE_NAMES = ("2030-02-03.webp", "2030-02-03-dark.webp", "2030-02-04.webp", "2030-02-04-dark.webp", "2030-02-05.webp", "2030-02-05-dark.webp")


@pytest.fixture
def plates(tmp_path):
    folder = tmp_path / "plates"
    folder.mkdir()
    for name in PLATE_NAMES:
        (folder / name).write_bytes(name.encode())
    return folder


def night(template="S1_PLATE", date="2030-02-03"):
    """The invented record, with the checksums of the two plates that the fixture holds for its date."""
    record = listen_records.night(template, date)
    return record | {"plates": {name: hashlib.sha256(f"{date}{ending}.webp".encode()).hexdigest()
                                for name, ending in (("light", ""), ("dark", "-dark"))}}


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_page_is_whole_without_a_script(template):
    built = page(night(template))
    text = " ".join("".join(built.text).split())
    assert "Lantern" in text and "The Door Left Open" in text and "Sample Ensemble" in text and "Avery Example" in text
    assert built.all("html")[0]["data-template"] == template
    assert len(built.all("h1")) == 1
    audio, = built.all("audio")
    assert audio["src"] == "https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32"
    assert "controls" not in audio and "autoplay" not in audio and audio["preload"] == "metadata"


@pytest.mark.parametrize("template", TEMPLATES)
def test_nothing_is_inline_and_no_other_host_is_named(template):
    built = page(night(template))
    for tag, attrs in built.tags:
        assert "style" not in attrs and not any(name.startswith("on") for name in attrs), tag
        for name in ("src", "href"):
            if attrs.get(name):
                assert urlsplit(attrs[name]).netloc in ALLOWED_HOSTS
    assert not built.all("style") and all(script.get("src") for script in built.all("script"))


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_date_and_the_photographer_are_shown_once(template):
    text = "".join(Page(night_html(read_night(night(template)), Files(), False).split("<main>")[1]).text)
    assert text.count("3 February 2030") == 1
    assert text.count("Avery Example") == 1


def test_no_text_from_outside_becomes_markup():
    record = night()
    for name in ("word", "phrase"):
        record[name] = f"<b>{name}</b>"
    record["lines"]["word"]["text"] = record["word"]
    record["lines"]["phrase"] = [{**record["lines"]["phrase"][0], "text": record["phrase"]}]
    record["piece"] |= {"word": record["word"], "title": "<b>title</b>", "maker": "<b>maker</b>"}
    record["photo"]["name"] = "<b>name</b>"
    html = night_html(read_night(record), Files(), True)
    assert not Page(html).all("b") and "<b>" not in html
    for name in ("word", "phrase", "title", "maker", "name"):
        assert f"&lt;b&gt;{name}&lt;/b&gt;" in html


def test_a_performer_is_not_named_as_the_author():
    record = night()
    record["piece"]["credit"] = "played by"
    built = page(record)
    assert built.all("button")[0]["aria-label"] == "Play “The Door Left Open” played by Sample Ensemble"


def test_the_music_credit_names_the_maker_the_source_and_the_licence_and_not_the_title():
    built = page(night())
    assert not built.classed("ctitle")
    credit = re.search(r'<div class="music-credit">(.*?)</div>', night_html(read_night(night()), Files(), False), re.S)[1]
    assert " ".join(re.sub(r"<[^>]+>", " ", credit).split()) == "Music: Sample Ensemble · Jamendo · CC BY 3.0"


def test_no_line_of_the_credits_ends_with_a_dot():
    """A dot at the end of a line stands alone there: it goes to the next line with what follows it."""
    for narrow in (True, False):
        credits = _credits_html(read_night(night()), narrow=narrow)
        assert credits.count(" ·\u00a0") + credits.count(">·\u00a0") == credits.count("·") == 3
    assert credits.count('<span class="end"><span class="dot">·\u00a0</span><a') == 1 and '<span class="end">·\u00a0<a' in _credits_html(read_night(night()), narrow=True)
    # On a phone the source and its licence may have a line of their own: then no dot stands before them.
    style = (ASSETS / "page.css").read_text("utf-8")
    assert '[data-phone="entry"] #credits dd .dot{display:none}' in style and "footer .end>a:first-of-type{margin-inline-end:.6em}" in style


def test_the_finished_plate_gives_a_listener_the_night_s_alt_text():
    night_ = read_night(night())
    waiting = night_html(night_, Files(), True).split('<template class="still">')[1].split("</template>")[0]
    assert night_.alt and 'alt=""' not in waiting and f'alt="{escape(night_.alt)}"' in waiting


def test_the_drawing_is_announced_as_an_engraving_of_the_photograph():
    script = (ASSETS / "drawn.js").read_text()
    assert "figure.setAttribute('aria-label', 'An engraving of ' + photograph.alt.replace(/^The /, 'the '));" in script


@pytest.mark.parametrize("ink, ground", [("#ffffff", "#1c1c1c"), ("#101010", "#f2f2f2")])
def test_lettering_can_be_read_before_the_photograph_arrives(ink, ground):
    record = {**night("S1_FRAME"), "ink": {"word": ink, "phrase": ink, "stop": ink}}
    assert f"figure img{{background:{ground}}}" in night_css(read_night(record))


@pytest.mark.parametrize("template, bar", [("S1_PLATE", "3"), ("S1_SLEEVE", "2"), ("S1_ENTRY", "1")])
def test_each_template_keeps_its_own_bar(template, bar):
    assert page(night(template)).all("html")[0]["data-bar"] == bar


def test_words_from_outside_cannot_become_markup():
    record = night()
    record["piece"]["title"] = '<img src=x onerror="run()">'
    record["photo"]["name"] = "<script>run()</script>"
    built = page(record)
    assert len(built.all("img")) == 2 and [script.get("src") for script in built.all("script")] == ["/a/picture.js", "/a/bar.js"]
    assert '<img src=x onerror="run()">' in "".join(built.text)


def test_the_photograph_keeps_the_edition_s_crop_and_its_credit():
    built = page(night())
    photograph = built.all("img")[0]
    asked = parse_qs(urlsplit(photograph["src"]).query)
    assert (asked["w"], asked["h"], asked["fit"], asked["ixid"]) == (["1296"], ["864"], ["crop"], [IXID])
    assert photograph["alt"] == "The photograph for Lantern, by Avery Example."
    links = [link["href"] for link in built.all("a") if "unsplash.com" in link["href"]]
    assert links and all("utm_source=" in link and "utm_medium=referral" in link for link in links)


def test_the_finished_plate_waits_in_a_template_so_that_it_is_not_loaded():
    html = night_html(read_night(night()), Files(), True)
    waiting = re.search(r'<template class="still">(.*?)</template>', html, re.S)[1]
    assert "/2030-02-03/plate.webp" in waiting and "/2030-02-03/plate-dark.webp" in waiting
    assert "plate" not in html.replace(waiting, "").split("<figure>")[1].split("</figure>")[0]
    assert "plate-dark" not in night_html(read_night(night()), Files(), False)


def test_a_recording_without_loudness_gets_the_plain_bar():
    record = night()
    assert page(record).all("html")[0]["data-bar"] == "3"
    record["recording"]["shape"] = None
    built = page(record)
    assert built.all("html")[0]["data-bar"] == "2"
    assert "data-shape" not in built.classed("bar")[0]


def test_the_page_names_its_icon_so_that_no_browser_asks_for_a_missing_one():
    icon, = [link for link in page(night()).all("link") if link["rel"] == "icon"]
    assert icon == {"rel": "icon", "type": "image/svg+xml", "href": "/a/icon.svg"}


def test_the_slider_says_what_it_is_before_the_script_runs():
    slider, = [attrs for _, attrs in page(night()).tags if attrs.get("role") == "slider"]
    assert slider["aria-valuemax"] == "223" and slider["aria-valuenow"] == "0"
    assert slider["aria-valuetext"] == "0 seconds of 3 minutes 43 seconds"


def test_lettering_on_the_photograph_keeps_its_measured_place():
    css = night_css(read_night(night("S1_SUBTITLE")))
    word = re.search(r'\] \.word\{(.*?)\}', css)[1]
    assert "right:4.8333%" in word and "color:#ffffff" in word and "text-align:right" in word
    phrase = re.search(r'\] \.phrase\{(.*?)\}', css)[1]
    assert "left:50%" in phrase and "max(15px," in phrase and "color:#fafafa" in phrase


def test_a_browser_that_cannot_trim_a_text_box_gets_the_same_gaps():
    css = night_css(read_night(night()))
    fallback = css.split("@supports not (text-box:trim-both cap alphabetic)")[1]
    assert ".word::before{margin-bottom:-0.21em}" in fallback and ".word::after{margin-top:-0.2em}" in fallback
    assert ".phrase::before{margin-bottom:-0.3291em}" in fallback and ".phrase::after{margin-top:-0.3204em}" in fallback


def test_the_night_s_colours_follow_the_reader_s_theme():
    css = night_css(read_night(night()))
    light, dark = css.split("@media (prefers-color-scheme:dark)")
    assert "--bg:#fcefee" in light and "--bg:#170d0c" in dark
    assert "--word:#221d1c" in light


def test_the_site_shows_the_newest_night_first_and_keeps_the_others(tmp_path, plates):
    out = tmp_path / "site"
    report = build_site([night(), night("S1_FRAME", "2030-02-04")], plates, out)
    assert report.nights == ["2030-02-04", "2030-02-03"] and report.left_out == []
    newest = (out / "index.html").read_text("utf-8")
    assert newest == (out / "2030-02-04/index.html").read_text("utf-8")
    assert f'<link rel="canonical" href="{SITE}/2030-02-04/">' in newest
    assert marked(out / "2030-02-03", "plate-dark.webp").read_bytes() == b"2030-02-03-dark.webp"
    assert marked(out / "2030-02-04", "plate-dark.webp").read_bytes() == b"2030-02-04-dark.webp"


def test_every_file_a_page_names_is_in_the_folder_and_nothing_else_is(tmp_path, plates):
    out = tmp_path / "site"
    build_site([night(), night("S1_FRAME", "2030-02-04")], plates, out)
    named = set()
    for path in [*out.rglob("*.html"), *out.rglob("*.css")]:
        text = path.read_text("utf-8")
        named |= set(re.findall(r'(?:href|src|srcset)="(/[^"?]*[^"/?])"', text)) | set(re.findall(r"url\((/[^)]+)\)", text))
    files = {"/" + str(path.relative_to(out)) for path in out.rglob("*") if path.is_file()}
    assert named <= files
    unnamed = {name for name in files - named if not name.startswith("/fonts/OFL-") and not name.endswith("index.html")}
    assert unnamed == {"/.htaccess", "/LICENCES.txt"}


def test_a_wrong_night_is_left_out_and_named(tmp_path, plates):
    broken, no_plate = night("S1_FRAME", "2030-02-04"), night("S1_PLATE", "2030-02-05")
    broken["word"] = ""
    (plates / "2030-02-05.webp").unlink()
    report = build_site([night(), broken, no_plate, night(), "text"], plates, tmp_path / "site")
    assert report.nights == ["2030-02-03"]
    assert [date for date, _ in report.left_out] == ["2030-02-04", "2030-02-05", "2030-02-03", "?"]
    assert "word" in report.left_out[0][1] and "plate" in report.left_out[1][1] and "second" in report.left_out[2][1]


@pytest.mark.parametrize("name", ["2030-02-03.webp", "2030-02-03-dark.webp"])
def test_a_plate_that_is_not_the_one_the_record_names_gets_no_page(name, tmp_path, plates):
    """After a crash between two renames of the join, one plate is new and the other still the old night's."""
    (plates / name).write_bytes(b"the plate of another night")
    report = build_site([night(), night("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    assert report.nights == ["2030-02-04"]
    assert [date for date, _ in report.left_out] == ["2030-02-03"] and "plate" in report.left_out[0][1]
    assert not (tmp_path / "site/2030-02-03").exists()


def test_a_night_whose_dark_plate_is_missing_gets_no_page(tmp_path, plates):
    (plates / "2030-02-03-dark.webp").unlink()
    report = build_site([night(), night("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    assert report.nights == ["2030-02-04"] and "plate" in report.left_out[0][1]


def test_a_record_that_may_not_go_public_gets_no_page(tmp_path, plates):
    planted = night("S1_FRAME", "2030-02-04") | {"planted": "private text"}
    private = night("S1_PLATE", "2030-02-04")
    private["piece"]["title"] = "/home/someone/x"
    for record in (planted, private):
        report = build_site([night(), record], plates, tmp_path / str(len(record)))
        assert report.nights == ["2030-02-03"] and [date for date, _ in report.left_out] == ["2030-02-04"]


def test_without_any_night_no_folder_is_written(tmp_path, plates):
    with pytest.raises(ValueError, match="no edition can be shown"):
        build_site([{}], plates, tmp_path / "site")
    assert not (tmp_path / "site").exists()


def test_a_folder_in_use_is_never_overwritten(tmp_path, plates):
    (tmp_path / "site").mkdir()
    (tmp_path / "site/kept.txt").write_text("kept")
    with pytest.raises(ValueError, match="not empty"):
        build_site([night()], plates, tmp_path / "site")
    assert (tmp_path / "site/kept.txt").read_text() == "kept"


def test_the_host_allows_only_the_photograph_and_the_recording(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    rules = (tmp_path / "site/.htaccess").read_text("utf-8")
    policy = re.search(r'Content-Security-Policy "([^"]+)"', rules)[1]
    assert "default-src 'self'" in policy and "unsafe" not in policy and "{" not in policy
    assert "media-src https://prod-1.storage.jamendo.com;" in policy
    assert "img-src 'self' https://images.unsplash.com;" in policy


def marked(folder, name):
    """The one file of the folder that has this name with a mark of its content."""
    stem, ending = name.rsplit(".", 1)
    found = [path for path in folder.iterdir() if re.fullmatch(rf"{re.escape(stem)}\.[0-9a-f]{{10}}\.{ending}", path.name)]
    assert len(found) == 1, (name, sorted(path.name for path in folder.iterdir()))
    return found[0]


def test_a_browser_keeps_only_files_whose_name_changes_with_their_content(tmp_path, plates):
    out = tmp_path / "site"
    build_site([night()], plates, out)
    rules = (out / ".htaccess").read_text("utf-8")
    kept = {}
    for pattern, value in re.findall(r'<FilesMatch "([^"]+)">\s*Header set Cache-Control "([^"]+)"', rules):
        for path in out.rglob("*"):
            if path.is_file() and re.search(pattern, path.name):
                kept[str(path.relative_to(out))] = value
    assert kept["index.html"] == kept["2030-02-03/index.html"] == "no-cache"
    folder = out / "2030-02-03"
    night_files = {path.name: path for path in folder.iterdir() if path.name != "index.html"}
    assert {marked(folder, name).name for name in ("night.css", "plate.webp", "plate-dark.webp")} == set(night_files)
    for name, path in night_files.items():
        assert kept[f"2030-02-03/{name}"] == "public, max-age=31536000, immutable"
        assert name.split(".")[-2] == hashlib.sha256(path.read_bytes()).hexdigest()[:10]
    assert f'href="/2030-02-03/{marked(folder, "night.css").name}"' in (folder / "index.html").read_text("utf-8")
    assets = list((out / "a").iterdir())
    assert assets and all(kept[f"a/{path.name}"] == "public, max-age=31536000, immutable" for path in assets)
    assert "ErrorDocument" not in rules


def test_a_file_that_cannot_be_read_leaves_out_its_own_night_only(tmp_path, plates, capsys):
    (plates / "2030-02-04.webp").chmod(0)
    records = tmp_path / "records"
    records.mkdir()
    (records / "a.json").write_text(json.dumps(night()), "utf-8")
    (records / "b.json").write_text(json.dumps(night("S1_FRAME", "2030-02-04")), "utf-8")
    (records / "c.json").mkdir()
    try:
        assert main(["--records", str(records), "--plates", str(plates), "--out", str(tmp_path / "site")]) == 0
    finally:
        (plates / "2030-02-04.webp").chmod(0o644)
    printed = capsys.readouterr()
    assert printed.out == "pages: 1\n" and "c.json" in printed.err and "2030-02-04" in printed.err


def test_the_folder_may_be_named_through_a_link_or_as_here(tmp_path, plates, monkeypatch):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    build_site([night()], plates, tmp_path / "link")
    assert (tmp_path / "real/index.html").is_file() and (tmp_path / "link").is_symlink()


def test_the_photograph_keeps_the_edition_s_own_rule_for_the_crop():
    record = night()
    record["photo"]["src"] += "&fit=crop&crop=entropy,edges"
    asked = parse_qs(urlsplit(page(record).all("img")[0]["src"]).query)
    assert asked["crop"] == ["entropy,edges"]


def test_the_history_of_the_folder_is_never_served(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    hidden = re.search(r'RedirectMatch 404 "([^"]+)"', (tmp_path / "site/.htaccess").read_text("utf-8"))[1]
    for path in ("/.git/", "/.git/config", "/.github/x", "/.gitignore"):
        assert re.search(hidden, path)
    for path in ("/", "/2030-02-03/", "/a/page.0123456789.css", "/fonts/OFL-Gloock.txt"):
        assert not re.search(hidden, path)
    assert r"RewriteRule (^|/)\. - [R=404,L]" in (tmp_path / "site/.htaccess").read_text("utf-8")


def test_a_file_error_leaves_no_half_built_folder(tmp_path, plates, monkeypatch):
    def fail(*_):
        raise OSError("disk full")
    monkeypatch.setattr("src.sound.listen_page._licences", fail)
    with pytest.raises(OSError):
        build_site([night()], plates, tmp_path / "site")
    assert [path.name for path in tmp_path.iterdir()] == ["plates"]


def test_every_licence_is_written_beside_the_pages(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    text = (tmp_path / "site/LICENCES.txt").read_text("utf-8")
    assert "The Door Left Open" in text and "by Sample Ensemble, CC BY 3.0 https://creativecommons.org/licenses/by/3.0/" in text
    assert "https://www.jamendo.com/track/1000001" in text


def test_the_command_reports_what_it_left_out(tmp_path, plates, capsys):
    records = tmp_path / "records"
    records.mkdir()
    (records / "a.json").write_text(json.dumps(night()), "utf-8")
    (records / "b.json").write_text("{", "utf-8")
    (records / "c.json").write_text("[" * 200_000, "utf-8")
    assert main(["--records", str(records), "--plates", str(plates), "--out", str(tmp_path / "site")]) == 0
    printed = capsys.readouterr()
    assert printed.out == "pages: 1\n" and "b.json" in printed.err and "c.json" in printed.err


def silent(template="S1_PLATE", date="2030-02-03"):
    return night(template, date) | {"piece": None, "recording": None}


@pytest.mark.parametrize("template", TEMPLATES)
def test_a_night_without_music_is_a_whole_page_that_does_not_speak_of_music(template):
    record = silent(template)
    html = night_html(read_night(record), Files(), False)
    assert not re.search(r"music|audio|player|jamendo|wikimedia|class=\"(sound|bar|title|ctitle)|role=\"status|bar\.js", html, re.I)
    assert escape(record["word"]) in html and escape(record["photo"]["name"]) in html and "Back to the edition" in html
    assert "/a/picture.js" in html and "<title>" + escape(record["word"]) + " · 3 February 2030</title>" in html


def test_the_script_of_the_bar_comes_only_with_music():
    with_music = night_html(read_night(night()), Files(), False)
    assert with_music.index("/a/picture.js") < with_music.index("/a/bar.js")


def test_a_site_without_music_allows_no_sound_host_and_credits_no_piece(tmp_path, plates):
    build_site([silent()], plates, tmp_path / "site")
    assert "media-src 'none'" in (tmp_path / "site/.htaccess").read_text("utf-8")
    assert "Music" not in (tmp_path / "site/LICENCES.txt").read_text("utf-8")


def test_only_the_nights_with_music_are_in_the_licences(tmp_path, plates):
    build_site([night(), silent("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    licences = (tmp_path / "site/LICENCES.txt").read_text("utf-8")
    assert "2030-02-03" in licences and "2030-02-04" not in licences and (tmp_path / "site/2030-02-04/index.html").is_file()


# The site is a personal and unpaid page. These words would make it something else.
OFFERS = (r"advert|sponsor|affiliate|donat|\bbuy\b|\bshop\b|\bprices?\b|\bhire\b|available for|\bcontact\b|r[ée]sum[ée]\b|\bcv\b|"
          r"portfolio|capstone|subscribe|sign up|analytics|gtag|cookie|<form|<iframe")
OUTSIDE = {"github.com", "unsplash.com", "images.unsplash.com", "www.jamendo.com", "prod-1.storage.jamendo.com", "commons.wikimedia.org",
           "upload.wikimedia.org", "creativecommons.org", "readmeproject.app", "openfontlicense.org", "scripts.sil.org", "www.w3.org"}


PROFILE = "https://unsplash.com/@averyexample?utm_source=siyuan_zhu_profile&utm_medium=referral"
PHOTO_PAGE = "https://unsplash.com/photos/exampleid?utm_source=siyuan_zhu_profile&utm_medium=referral"
EDITION_LINK = "https://github.com/Siyuan-Zhu"
TRACK = "https://www.jamendo.com/track/1000001"
LICENCE = "https://creativecommons.org/licenses/by/3.0/"


def expected_links(music, date="2030-02-03"):
    """Every link of a page, in order, the same on every template. Only a night with music has a link to a recording's source or a licence,
    and to the privacy page (the owner, 19 Dec 2026, 18:12: "Show on music nights", for Jamendo's API terms 3.1)."""
    return [PROFILE, PHOTO_PAGE] + ([TRACK, LICENCE] if music else []) + [EDITION_LINK] + ([f"/privacy/?from={date}"] if music else [])


# What each page says besides the night's own words, which are shown here as {word}, {title} and so on.
RECORD_WORDS = [("The Door Left Open", "{title}"), ("Sample Ensemble", "{maker}"), ("Avery Example", "{photographer}"), ("3 February 2030", "{date}"),
                ("A light kept for whoever comes late", "{phrase}"), ("A light kept", "{phrase}"), ("for whoever comes late", "{phrase}"),
                ("Lantern", "{word}"), ("3′43″", "{length}")]
FIXED_WORDS = {
    True: [".", "0 seconds of 3 minutes 43 seconds", "Back to the edition", "Privacy", "CC BY 3.0", "Jamendo", "Music:", "Music for this edition",
           "Photograph:", "Play “{title}” by {maker}", "Position in the piece", "This photograph on Unsplash", "Unsplash",
           "{word} · {date}", "{word}. {phrase}.", "·", "·", "·", "“{title}” by {maker}"],
    False: [".", "Back to the edition", "Photograph:", "This photograph on Unsplash", "Unsplash", "{word} · {date}", "{word}. {phrase}.", "·"],
}


def fixed_words(record):
    built = Page(night_html(read_night(record), Files(), False))
    found = [text.strip() for text in built.text if text.strip()]
    for tag, attributes in built.tags:
        found += [attributes[name] for name in ("aria-label", "data-name", "aria-valuetext") if attributes.get(name)]
        if tag == "meta" and attributes.get("name") == "description":
            found.append(attributes["content"])
    words = []
    for text in found:
        for real, token in RECORD_WORDS:
            text = text.replace(real, token)
        if not re.fullmatch(r"\{\w+\}", text):
            words.append(text)
    return sorted(words)


@pytest.mark.parametrize("music", [True, False])
@pytest.mark.parametrize("template", TEMPLATES)
def test_a_page_links_only_where_it_should_and_says_only_what_it_should(template, music):
    record = night(template) if music else silent(template)
    built = page(record)
    assert [attributes["href"] for attributes in built.all("a")] == expected_links(music)
    assert fixed_words(record) == sorted(FIXED_WORDS[music])


REFUSED = r"mailto:|sendBeacon|fetch\(|XMLHttpRequest|Set-Cookie"


def test_the_site_sells_nothing_offers_nothing_and_counts_nobody(tmp_path, plates):
    records = [(silent if number % 2 else night)(template, f"2030-03-{number:02d}") for number, template in enumerate(TEMPLATES, 1)]
    for record in records:
        for ending in ("", "-dark"):
            (plates / f"{record['date']}{ending}.webp").write_bytes(f"{record['date']}{ending}.webp".encode())
    build_site(records, plates, tmp_path / "site")
    pages = [path for path in (tmp_path / "site").rglob("*") if path.suffix in {".html", ".js", ".css", ".svg"} or path.name in {"LICENCES.txt", ".htaccess"}]
    assert len([path for path in pages if path.name == "index.html"]) == len(records) + 2  # the front page is a copy of the newest night; the privacy page is the one more
    assert {path.suffix for path in pages} >= {".html", ".js", ".css", ".svg", ".txt", ""}
    for path in pages:
        text = path.read_text("utf-8")
        # The privacy page says that the page sets no cookies: the one place where the word belongs.
        assert path.parent.name == "privacy" and not re.search(OFFERS.replace("|cookie", ""), text, re.I) or not re.search(OFFERS, text, re.I), path
        assert not re.search(REFUSED, text, re.I), path
        assert {urlsplit(address).netloc for address in re.findall(r"https?://[^\s\"'<>);]+", text)} <= OUTSIDE, path
    for record in records:
        built = Page((tmp_path / "site" / record["date"] / "index.html").read_text("utf-8"))
        assert [attributes["href"] for attributes in built.all("a")] == expected_links(bool(record["piece"]), record["date"])
    front = Page((tmp_path / "site/index.html").read_text("utf-8"))
    assert [attributes["href"] for attributes in front.all("a")] == expected_links(bool(records[-1]["piece"]), records[-1]["date"])


def test_a_front_page_without_music_still_allows_the_recording_of_an_older_night(tmp_path, plates):
    build_site([night(), silent("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    policy = re.search(r'Content-Security-Policy "([^"]+)"', (tmp_path / "site/.htaccess").read_text("utf-8"))[1]
    assert "media-src https://prod-1.storage.jamendo.com;" in policy and "media-src 'none'" not in policy
    assert "<audio" not in (tmp_path / "site/index.html").read_text("utf-8")


def test_an_empty_piece_with_an_empty_recording_is_not_a_night_without_music(tmp_path, plates):
    record = night() | {"piece": {}, "recording": {}}
    with pytest.raises(ValueError):
        read_night(record)
    with pytest.raises(ValueError, match="no edition can be shown"):
        build_site([record], plates, tmp_path / "site")
    report = build_site([record, silent("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    assert report.nights == ["2030-02-04"] and [date for date, _ in report.left_out] == ["2030-02-03"]


@pytest.mark.parametrize("music", [True, False])
@pytest.mark.parametrize("template", TEMPLATES)
def test_the_footer_says_exactly_this(template, music):
    html = night_html(read_night(night(template) if music else silent(template)), Files(), False)
    footer = re.search(r"<footer>(.*?)</footer>", html, re.S)[1]
    text = " ".join(re.sub(r"<[^>]+>", " ", footer).split())
    expected = ["3 February 2030", "Photograph: Avery Example · Unsplash"]
    expected += ["Music: Sample Ensemble · Jamendo · CC BY 3.0"] if music else []
    assert text == " ".join(expected + ["Back to the edition"] + (["Privacy"] if music else []))


@pytest.mark.parametrize("number,name", list(enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                                        "September", "October", "November", "December"], 1)))
def test_each_month_is_named_in_full(number, name):
    for record in (night("S1_PLATE", f"2030-{number:02d}-05"), silent("S1_PLATE", f"2030-{number:02d}-05")):
        html = night_html(read_night(record), Files(), False)
        assert f"<time class=\"fdate caps\" datetime=\"2030-{number:02d}-05\">5 {name} 2030</time>" in html


def _split_media(css):
    """The style outside every @media block, and each block's query with its body."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    outside, blocks, depth, start, query = [], [], 0, 0, ""
    for index, char in enumerate(css):
        if char == "{":
            if depth == 0 and css[start:index].lstrip().startswith("@media"):
                query, body_from = css[start:index].strip(), index + 1
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and query:
                blocks.append((query, css[body_from:index]))
                query, start = "", index + 1
            elif depth == 0:
                outside.append(css[start:index + 1])
                start = index + 1
    return "".join(outside), blocks


def test_when_the_photograph_fails_a_phone_still_reads_the_date_and_the_name():
    # The still picture's own line is only 5 or 6 px high on a phone, so the live lines must show there.
    outside, blocks = _split_media((ASSETS / "page.css").read_text("utf-8"))
    clip = "clip-path:inset(50%)"
    hidden = [rule for rule in outside.split("}") if clip in rule]
    assert any('[data-photo="plate"] .word' in rule and '[data-photo="plate"] .phrase' in rule for rule in hidden)
    assert not any(".pdate" in rule or ".pcredit" in rule for rule in hidden)
    wide = [body for query, body in blocks if query.replace(" ", "") == "@media(min-width:601px)"]
    assert len(wide) == 1 and '[data-photo="plate"] .pdate' in wide[0] and '[data-photo="plate"] .pcredit' in wide[0] and clip in wide[0]


@pytest.mark.parametrize("music", [True, False])
@pytest.mark.parametrize("template", TEMPLATES)
def test_every_page_shows_its_date_once_where_a_reader_sees_it(template, music):
    # An older night must never look like today's.
    record = night(template) if music else silent(template)
    html = night_html(read_night(record), Files(), False)
    body = re.sub(r"<template.*?</template>", "", html.split("<main>")[1], flags=re.S)
    assert re.sub(r"<[^>]+>", " ", body).count("3 February 2030") == 1
    assert "readmeproject.app/2030-02" not in body and not re.search(r"yesterday|earlier|previous|archive", body, re.I)


def test_the_opening_note_does_not_say_that_every_edition_has_music():
    from src.sound import listen_page
    note = " ".join(listen_page.__doc__.split())
    assert "without music" in note and "that has a piece of music" not in note


def test_the_front_page_is_the_newest_night_also_without_music(tmp_path, plates):
    build_site([night(), silent("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    front = (tmp_path / "site/index.html").read_text("utf-8")
    assert "4 February 2030" in front and "3 February 2030" not in front and "<audio" not in front
    assert "3 February 2030" in (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")


def test_before_the_new_night_is_up_the_front_page_is_the_whole_night_before(tmp_path, plates):
    # The picture on the profile leads to the front page, so a press never ends on an error page.
    build_site([night()], plates, tmp_path / "site")
    front = (tmp_path / "site/index.html").read_text("utf-8")
    assert "3 February 2030" in front and "<main>" in front



# The sound bar comes in only when the recording is there and can play

SCRIPT = (ASSETS / "bar.js").read_text("utf-8")
STYLE = (ASSETS / "page.css").read_text("utf-8")


def test_the_bar_and_the_music_credit_keep_their_place_and_are_hidden_until_the_script_has_the_recording():
    built = page(night())
    assert built.all("html")[0]["data-state"] == "ready" and built.classed("bar")[0]["data-state"] == "ready"
    assert len(built.classed("music-credit")) == 1 and "data-sound" not in built.all("html")[0]
    outside, _ = _split_media(STYLE)
    assert "html:not([data-sound=here]) .sound,html:not([data-sound=here]) .music-credit{visibility:hidden}" in outside
    assert "display:none" not in outside.split("html:not([data-sound=here]) .sound")[1].split("}")[0]


def test_the_player_is_not_seen_and_asks_for_the_beginning_of_the_recording_only():
    audio, = page(night()).all("audio")
    assert audio["preload"] == "metadata" and "controls" not in audio and "autoplay" not in audio
    assert "plain" not in re.sub(r"class=\"plain\"", "", STYLE.replace(".plain", "")) and "@keyframes plain" not in STYLE


def test_the_bar_comes_in_at_load_from_the_length_of_the_piece_and_does_not_wait_for_the_recording():
    arrival = SCRIPT.split("// The bar comes in")[1]
    assert "root.dataset.sound = 'here'" in arrival and ".then(open)" in arrival and "setTimeout(open, 5000)" in arrival
    assert "addEventListener('load', open" not in arrival  # the window's load event waits for the recording's metadata
    assert "solid" not in arrival and "arrived" not in arrival.split("const gone")[0]
    # An error before the recording has come or been pressed still takes the bar and the music credit away.
    assert "audio.addEventListener('error', gone)" in arrival and "root.dataset.music = 'gone'" in arrival
    for event in ("loadedmetadata", "loadeddata", "canplay", "durationchange"):
        assert f"'{event}'" in arrival


def test_a_press_that_waits_for_the_recording_shows_on_the_mark_without_a_word():
    assert "bar.toggleAttribute('data-wait', wanted && !moved)" in SCRIPT
    assert "if (wanted && !moved) mark.setAttribute('aria-busy', 'true'); else mark.removeAttribute('aria-busy');" in SCRIPT
    # The mark keeps 3:1 against the ground while it waits: never fainter than .72 (3:1 needs .69 on the lightest grounds).
    faint = [float(value) for value in re.findall(r"\.bar\[data-wait\] \.mark svg\{opacity:(\.\d+)\}|@keyframes wait\{to\{opacity:(\.\d+)\}\}", STYLE) for value in value if value]
    assert len(faint) == 2 and min(faint) >= .72, faint


def test_one_word_for_a_screen_reader_after_an_early_press_is_clipped_off_the_screen():
    # The script's one word, in its own status element, after a press that has waited 1 s for the recording; never seen.
    assert SCRIPT.count("'Loading'") == 1 and "said.setAttribute('role', 'status');" in SCRIPT
    assert "const word = wanted && !moved && now() - pressedAt > 1000 ? 'Loading' : '';" in SCRIPT
    outside, _ = _split_media(STYLE)
    assert re.search(r"\.said\{position:absolute;width:1px;height:1px;margin:-1px;padding:0;border:0;o\w+:hidden;clip-path:inset\(50%\);white-space:nowrap\}", outside)


def test_the_safari_load_never_runs_during_a_download_or_after_a_press():
    # load() drops a play that is waiting and starts the download again.
    ask = SCRIPT.split("const ask = () => {")[1].split("};")[0]
    assert "started" in ask and "audio.networkState === audio.NETWORK_LOADING" in ask and ask.count("audio.load();") == 1


def test_there_are_three_states_and_no_visible_word():
    assert "The three states of the sound: ready, plays, paused" in SCRIPT
    for old in ("Waiting", "did not load", "SPOKEN", "creditTitle", "failed", "waiting"):
        assert old not in SCRIPT, old
    html = night_html(read_night(night()), Files(), True)
    assert not re.search(r"role=\"(status|alert|log)\"|aria-live|class=\"sr\"", html)
    assert "[data-state=plays]" in STYLE and "[data-state=playing]" not in STYLE and "[data-state=rest]" not in STYLE


def test_a_break_in_the_line_gets_one_try_again_by_itself_and_then_the_mark_is_play():
    assert re.search(r"\bGIVE_UP = 12000\b", SCRIPT) and "const giveUp" in SCRIPT and "tries === 0" in SCRIPT
    assert "audio.pause(); show();" in SCRIPT and "wanted && state === 'ready' ? 'ready'" in SCRIPT and "sound.hidden" not in SCRIPT and "bar.hidden" not in SCRIPT


def test_the_page_sends_no_referrer_and_the_player_is_told_nothing_of_the_visitor():
    html = night_html(read_night(night()), Files(), True)
    assert '<meta name="referrer" content="no-referrer">' in html
    assert "document.cookie" not in SCRIPT and "localStorage" not in SCRIPT and "sessionStorage" not in SCRIPT


# Missing parts (point 3)

PICTURE = (ASSETS / "picture.js").read_text("utf-8")


def test_when_neither_the_photograph_nor_the_plate_comes_the_page_keeps_its_ground_and_shows_nothing_broken():
    assert "root.dataset.photo = 'none'" in PICTURE
    assert "createElement('div')" in PICTURE and "blank.className = 'blank'" in PICTURE and "photograph.replaceWith(blank)" in PICTURE
    assert "image.addEventListener('error', none" in PICTURE and "figure img,figure .blank{" in STYLE


def test_the_plate_is_asked_for_only_after_the_photograph_fails():
    html = night_html(read_night(night()), Files(), True)
    outside = re.sub(r"<template class=\"still\">.*?</template>", "", html, flags=re.S)
    assert "plate.webp" not in outside and "plate-dark.webp" not in outside
    assert "usePlate" in PICTURE and "importNode" in PICTURE


def test_without_the_script_there_is_no_bar_no_credit_and_no_player_to_see():
    outside, _ = _split_media(STYLE)
    assert "visibility:hidden" in outside.split("html:not([data-sound=here]) .sound")[1].split("}")[0]
    assert not re.search(r"<script[^>]*>[^<]", night_html(read_night(night()), Files(), True))


def test_a_night_without_music_has_no_bar_no_player_and_no_script_for_them():
    html = night_html(read_night(silent()), Files(), True)
    assert not re.search(r"class=\"(sound|bar|music-credit)\"|<audio|role=\"(slider|status)\"|bar\.js|referrer", html.replace('<meta name="referrer" content="no-referrer">', ""))


# Hands and keys (point 6)


def test_the_title_is_not_a_press_area_and_the_mark_and_the_credit_links_are_44_px():
    outside, _ = _split_media(STYLE)
    assert re.search(r"\.title\{[^}]*pointer-events:none", outside)
    assert re.search(r"\.mark\{[^}]*width:44px;height:44px", outside)
    assert re.search(r"footer a\{[^}]*min-height:44px;min-width:44px", outside)
    assert "title.addEventListener('click'" not in SCRIPT


def test_the_track_starts_beyond_the_area_of_the_mark_and_below_it_on_the_one_line_bar():
    outside, _ = _split_media(STYLE)
    assert "column-gap:max(.6em,18px)" in outside and 'row-gap:max(.34em,30px)' in outside


def test_space_and_enter_are_the_play_control_s_alone_and_arrows_move_5_s():
    assert "event.key === ' '" not in SCRIPT and "'Enter'" not in SCRIPT
    assert "ArrowRight: here + 5" in SCRIPT and "ArrowLeft: here - 5" in SCRIPT
    assert "bar.addEventListener('keydown'" in SCRIPT and "track.addEventListener('keydown'" not in SCRIPT
    assert not re.search(r"document\.addEventListener\('key", SCRIPT)


# The plug for a template's own file (point 3) and the place of the music (point 4)

KIND = TemplateKind(name="drawing.svg", version=2, longest=2000)
DRAWING = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 8"><rect width="12" height="8" fill="#888"/></svg>'


def drawing(date="2030-02-03", **changes):
    """An invented template file, as its maker would write it: of version 2, with its length and hash."""
    values = {"version": 2, "night": date, "length": len(DRAWING), "sha256": hashlib.sha256(DRAWING).hexdigest(), "data": DRAWING} | changes
    return TemplateFile(**values)


def template_arguments():
    """For the browser check: one invented kind for the Plate template and one whole file for its night."""
    return {"templates": {"2030-02-03": drawing()}, "kinds": {"S1_PLATE": KIND}}


def test_with_no_files_every_page_is_the_photograph_page_and_a_template_without_a_kind_names_no_fault(tmp_path, plates):
    assert set(TEMPLATE_KINDS) == set(TEMPLATES)
    for kinds, reason in ((TEMPLATE_KINDS, "missing"), ({}, None)):
        site = tmp_path / str(reason)
        report = build_site([night()], plates, site, kinds=kinds)
        html = (site / "2030-02-03/index.html").read_text("utf-8")
        assert report.pictures["2030-02-03"]["template"] == "photograph" and report.pictures["2030-02-03"]["reason"] == reason
        assert 'data-picture="photograph"' in html and ("data-fallback" in html) == bool(reason)


def test_a_whole_file_of_the_right_night_and_version_stands_in_the_photograph_s_place(tmp_path, plates):
    report = build_site([night()], plates, tmp_path / "site", **template_arguments())
    folder = tmp_path / "site/2030-02-03"
    html = (folder / "index.html").read_text("utf-8")
    svg = marked(folder, "drawing.svg")
    assert svg.read_bytes() == DRAWING
    built = Page(html)
    assert built.all("html")[0]["data-picture"] == "template" and "data-fallback" not in built.all("html")[0]
    assert built.all("img")[0]["src"] == f"/2030-02-03/{svg.name}" and "images.unsplash.com" not in html
    assert '<template class="still">' in html
    assert report.pictures["2030-02-03"]["template"] == "drawing.svg" and report.pictures["2030-02-03"]["reason"] is None


@pytest.mark.parametrize("change, reason", [({"length": len(DRAWING) + 9}, "cut"), ({"sha256": "0" * 64}, "damaged"),
                                            ({"night": "2030-02-04"}, "other night"), ({"version": 1}, "other version"),
                                            ({"version": 3}, "other version")])
def test_a_file_that_is_cut_damaged_of_another_night_or_of_another_version_gives_the_photograph_page_and_says_why(change, reason, tmp_path, plates):
    arguments = {"templates": {"2030-02-03": drawing(**change)}, "kinds": {"S1_PLATE": KIND}}
    report = build_site([night()], plates, tmp_path / "site", **arguments)
    html = (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")
    assert f'data-picture="photograph" data-fallback="{reason}"' in html or (f'data-fallback="{reason}"' in html and 'data-picture="photograph"' in html)
    assert "images.unsplash.com" in html and "drawing.svg" not in html
    assert not list((tmp_path / "site/2030-02-03").glob("drawing*"))
    assert report.pictures["2030-02-03"]["reason"] == reason and report.pictures["2030-02-03"]["template"] == "photograph"


def test_a_file_that_is_missing_or_too_long_gives_the_photograph_page_and_says_why(tmp_path, plates):
    report = build_site([night()], plates, tmp_path / "one", templates={}, kinds={"S1_PLATE": KIND})
    assert report.pictures["2030-02-03"]["reason"] == "missing"
    report = build_site([night()], plates, tmp_path / "two", templates={"2030-02-03": drawing()}, kinds={"S1_PLATE": TemplateKind("drawing.svg", 2, 10)})
    assert report.pictures["2030-02-03"]["reason"] == "too long"


def test_only_the_nights_of_a_template_with_a_kind_are_asked_for_a_file(tmp_path, plates):
    report = build_site([night(), night("S1_SLEEVE", "2030-02-04")], plates, tmp_path / "site", **template_arguments())
    assert report.pictures["2030-02-03"]["template"] == "drawing.svg"
    assert report.pictures["2030-02-04"] == report.pictures["2030-02-04"] | {"template": "photograph", "reason": None}


def test_the_credits_say_the_same_whichever_picture_the_page_shows(tmp_path, plates):
    build_site([night()], plates, tmp_path / "plain")
    build_site([night()], plates, tmp_path / "drawn", **template_arguments())
    footers = [re.search(r"<footer>(.*?)</footer>", (tmp_path / name / "2030-02-03/index.html").read_text("utf-8"), re.S)[1] for name in ("plain", "drawn")]
    assert footers[0] == footers[1] and "Drawing" not in footers[1]


def test_the_run_record_has_the_template_the_reason_the_time_and_the_weight_and_no_text_from_a_source(tmp_path, plates):
    report = build_site([night()], plates, tmp_path / "site", **template_arguments())
    note = report.pictures["2030-02-03"]
    assert set(note) == {"template", "space", "reason", "bytes", "disk_bytes", "built_at", "seconds"}
    assert note["bytes"] > len(DRAWING) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", note["built_at"]) and note["seconds"] >= 0
    for word in ("Lantern", "Door Left", "Avery", "Sample Ensemble", "light kept"):
        assert word not in json.dumps(report.pictures)



def test_text_counts_as_it_travels_and_a_packed_or_pictured_file_counts_whole():
    # The host compresses text on the way; a drawing that is already packed, a picture and a font go as they are.
    text = b"body{color:#111;margin:0}\n" * 4000
    for name in ("index.html", "page.css", "bar.js", "drawing.svg"):
        assert sent_size(name, text) < len(text) / 20, name
    for name in ("drawing.bin", "drawing-ink.webp", "plate.webp", "cormorant.woff2"):
        assert sent_size(name, text) == len(text), name


def test_the_run_record_weighs_the_page_as_sent_and_keeps_its_size_on_disk_beside_it(tmp_path, plates):
    big = DRAWING.replace(b"</svg>", b"<g>" + b'<rect width="1" height="1" fill="#888"/>' * 3000 + b"</g></svg>")
    roomy = {"S1_PLATE": TemplateKind(name="drawing.svg", version=2, longest=200_000)}
    small_report = build_site([night()], plates, tmp_path / "small", templates={"2030-02-03": drawing()}, kinds=roomy)
    big_report = build_site([night()], plates, tmp_path / "big", templates={"2030-02-03": drawing(data=big, length=len(big), sha256=hashlib.sha256(big).hexdigest())},
                            kinds=roomy)
    small, large = small_report.pictures["2030-02-03"], big_report.pictures["2030-02-03"]
    assert small["template"] == large["template"] == "drawing.svg"
    # On disk the larger drawing counts whole; as sent, its repeated text shrinks to a small part of that.
    assert large["disk_bytes"] - small["disk_bytes"] == len(big) - len(DRAWING)
    assert 0 < large["bytes"] - small["bytes"] < (len(big) - len(DRAWING)) / 20
    assert small["bytes"] < small["disk_bytes"]

def test_the_picture_follows_the_place_of_the_music_back_and_forth_and_stays_whole_after_the_end():
    # A seek back takes the picture back; at the end the page goes back to 0 by itself, and the picture stays whole until the next press or seek.
    assert "Math.max(reach" not in SCRIPT and "if (started) reach = part" in SCRIPT and "root.style.setProperty('--reach'" in SCRIPT
    assert "new CustomEvent('reach'" in SCRIPT and "follow(1)" in SCRIPT
    for name in ("visibilitychange", "resize", "orientationchange", "pageshow"):
        assert f"'{name}'" in SCRIPT
    assert ":root{--reach:0;" in STYLE


def test_with_reduced_motion_the_picture_follows_the_same_place_and_nothing_grows_or_slides():
    assert "Math.floor(reach * 8)" not in SCRIPT
    _, blocks = _split_media(STYLE)
    reduced = " ".join(body for query, body in blocks if "prefers-reduced-motion:reduce" in query.replace(" ", ""))
    assert ".mark:active{transform:none}" in reduced


# The photograph's sizes and the order of loading (points 1 and 8)


def test_the_photograph_has_a_size_for_a_phone_at_each_density_and_for_a_wide_screen():
    photograph = page(night()).all("img")[0]
    candidates = [part.rsplit(" ", 1) for part in photograph["srcset"].split(", ")]
    assert [width for _, width in candidates] == ["780w", "1040w", "1170w", "1296w", "2080w"]
    for address, width in candidates:
        asked = parse_qs(urlsplit(address).query)
        assert asked["w"] == [width[:-1]] and asked["ixid"] == [IXID] and asked["fit"] == ["crop"]
    assert parse_qs(urlsplit(photograph["src"]).query)["w"] == ["1296"]
    assert photograph["sizes"].startswith("(max-width:760px) 100vw, ") and photograph["width"] == "2080"


def test_a_phone_at_density_3_takes_a_picture_of_1170_and_not_the_one_of_a_desktop():
    # The browser takes the smallest candidate that is at least as wide as the shown width times the density.
    photograph = page(night()).all("img")[0]
    widths = [int(part.rsplit(" ", 1)[1][:-1]) for part in photograph["srcset"].split(", ")]
    needed = lambda shown, density: min(width for width in widths if width >= shown * density)
    assert needed(390, 3) == 1170 and needed(390, 2) == 780 and needed(1040, 1) == 1040 and needed(1296, 1) == 1296 and needed(1040, 2) == 2080


def test_the_words_and_colours_come_first_the_picture_next_and_the_scripts_last():
    html = night_html(read_night(night()), Files(), True)
    assert html.index("<h1") < html.index("<img") < html.index("</footer>") < html.index("<script")
    assert html.count("<script") == 2 and html.count('fetchpriority="low"') == 2 and html.count('fetchpriority="high"') == 1
    assert html.index("page.css") < html.index("<main>") and html.rindex("<script") > html.index("</footer>")


# Credits, a lost address, paper and short storage (points 7, 9, 12)


def test_the_credit_leads_to_the_photographer_and_to_the_photograph_with_the_two_values_on_every_template():
    for template in TEMPLATES:
        footer = re.search(r"<footer>(.*?)</footer>", night_html(read_night(night(template)), Files(), False), re.S)[1]
        links = [link["href"] for link in Page(footer).all("a") if "unsplash.com" in link["href"]]
        assert len(links) == 2
        assert all("utm_source=siyuan_zhu_profile" in link and "utm_medium=referral" in link for link in links)


def test_no_page_says_not_found_and_a_lost_address_leads_to_the_front_page_which_is_not_kept(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    assert not (tmp_path / "site/404.html").exists() and not (ASSETS / "404.html").exists()
    rules = (tmp_path / "site/.htaccess").read_text("utf-8")
    assert "ErrorDocument" not in rules and not re.search(r"not found", rules, re.I)
    redirect = re.search(r"RewriteCond %\{REQUEST_FILENAME\} !-f\n\s*RewriteCond %\{REQUEST_FILENAME\}/index\.html !-f\n\s*RewriteCond %\{REQUEST_URI\} !\\\.\(js\|css\|webp\|bin\|woff2\|svg\|txt\|png\|jpg\|ico\)\x24\n\s*RewriteRule \^ / \[R=302,L,E=(\w+):1\]", rules)
    assert redirect and f'Header always set Cache-Control "no-store" env={redirect[1]}' in rules
    assert rules.index(r"RewriteRule (^|/)\. - [R=404,L]") < rules.index("RewriteRule ^ / [R=302")


def test_a_page_is_asked_for_again_each_time_so_that_an_old_page_never_stays(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    rules = (tmp_path / "site/.htaccess").read_text("utf-8")
    kept = re.search(r'<FilesMatch "\\\.\(html\|txt\)\x24">\s*Header set Cache-Control "([^"]+)"', rules)
    assert kept and kept[1] == "no-cache"


def test_a_browser_is_told_to_forget_any_https_only_rule_it_keeps(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    rules = (tmp_path / "site/.htaccess").read_text("utf-8")
    assert 'Header always set Strict-Transport-Security "max-age=0"' in rules


@pytest.mark.parametrize("kept, fault", [("no-cache", False), ("public, max-age=300", False), ("public, max-age=3600", True), ("", True)])
def test_the_live_check_takes_a_page_that_is_asked_for_again_or_kept_10_minutes_at_most(kept, fault):
    from src.sound.listen_page import _page_faults
    page = Answer(200, {"content-type": "text/html; charset=utf-8", **HOST_HEADERS, **({"cache-control": kept} if kept else {})}, b"")
    assert any("kept longer" in line for line in _page_faults("/", page)) == fault


def test_printing_gives_dark_ink_on_white_without_the_bar_and_the_music_credit():
    _, blocks = _split_media(STYLE)
    paper = " ".join(body for query, body in blocks if query.replace(" ", "") == "@mediaprint")
    assert "background:#fff!important" in paper and "color:#000!important" in paper
    assert ".sound,.music-credit{display:none!important}" in paper


# Three places only (point 10)


def test_every_address_in_a_built_page_is_ours_unsplash_or_jamendo_and_no_cookie_is_set_or_read(tmp_path, plates):
    build_site([night(), night("S1_SLEEVE", "2030-02-05")], plates, tmp_path / "site")
    requested = set()
    for path in (tmp_path / "site").rglob("*"):
        if path.suffix not in {".html", ".css", ".js", ".svg"}:
            continue
        text = path.read_text("utf-8")
        assert not re.search(r"document\.cookie|localStorage|sessionStorage|indexedDB|sendBeacon|XMLHttpRequest|\bfetch\(|new WebSocket|navigator\.serviceWorker|Set-Cookie", text), path
        if path.suffix == ".html":
            html = re.sub(r"<a [^>]*>", "", text)
            requested |= {urlsplit(address).netloc for address in re.findall(r"(?:src|href|srcset)=\"(https?://[^\" ]+)", html)}
            requested |= {urlsplit(address).netloc for address in re.findall(r"(https://[^\s\",]+) \d+w", html)}
    assert requested <= {"readmeproject.app", "images.unsplash.com", "prod-1.storage.jamendo.com"}, requested
    rules = (tmp_path / "site/.htaccess").read_text("utf-8")
    assert 'Header always set Referrer-Policy "no-referrer"' in rules and "Set-Cookie" not in rules
    assert "img-src 'self' https://images.unsplash.com" in rules and "media-src https://prod-1.storage.jamendo.com" in rules
    assert "default-src 'self'" in rules and "connect-src" not in rules


# The check of a built site (point 12)

from src.sound.listen_page import Answer, check_site  # noqa: E402


HOST_HEADERS = {"content-security-policy": "default-src 'self'", "x-content-type-options": "nosniff", "referrer-policy": "no-referrer"}


def served(site, base="https://readmeproject.app", **changes):
    """Invented answers for a built folder: our files from the folder, the host's two rules, and the outside places as the tests set them."""
    def fetch(method, address, headers):
        if address in changes:
            return changes[address]
        if address.startswith(base):
            path = urlsplit(address).path
            target = site / path.lstrip("/") / ("index.html" if path.endswith("/") else "")
            if "/.git" in path:
                return Answer(404)
            if target.is_file():
                data = target.read_bytes()
                kind = "text/html" if target.suffix == ".html" else "application/octet-stream"
                return Answer(200, {"content-type": kind, **HOST_HEADERS, "cache-control": "public, max-age=300" if target.suffix == ".html" else "no-cache"}, data)
            if path.startswith("/.well-known/"):
                return Answer(200, {"content-type": "text/plain"}, b"x")
            if re.search(r"\.(js|css|webp|bin|woff2|svg|txt|png|jpg|ico)\Z", path):
                return Answer(404)
            return Answer(302, {"location": "/", "cache-control": "no-store"})
        if "jamendo.com/" in address and "trackid" in address:
            return Answer(206, {"content-type": "audio/mpeg"}, b"ID3" + bytes(100))
        return Answer(200, {"content-type": "text/html"}, b"x")
    return fetch


MUSIC_ADDRESS = "https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32"


@pytest.fixture
def built(tmp_path, plates):
    build_site([night(), silent("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    return tmp_path / "site"


def test_a_whole_site_with_good_answers_has_nothing_to_name(built):
    result = check_site("https://readmeproject.app", ["2030-02-04", "2030-02-03"], served(built))
    assert result.failures == [] and result.dead_music == []


@pytest.mark.parametrize("answer", [Answer(404), Answer(200, {"content-type": "text/html"}, b"<p>no</p>"), Answer(206, {"content-type": "audio/mpeg"}, b""), Answer(0)])
def test_a_music_address_that_does_not_answer_with_sound_is_named_and_its_night_is_dead(built, answer):
    result = check_site("https://readmeproject.app", ["2030-02-04", "2030-02-03"], served(built, **{MUSIC_ADDRESS: answer}))
    assert result.dead_music == ["2030-02-03"]
    assert any("2030-02-03" in failure and "music address" in failure for failure in result.failures)


def test_the_bar_comes_off_a_night_whose_music_is_dead_and_the_page_is_the_whole_edition(tmp_path, plates):
    report = build_site([night(), night("S1_FRAME", "2030-02-04")], plates, tmp_path / "site", without_music=["2030-02-03"])
    html = (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")
    assert "<audio" not in html and "bar.js" not in html and "Music" not in html and "Lantern" in html
    assert report.nights == ["2030-02-04", "2030-02-03"]


def test_a_missing_file_a_dead_link_and_a_wrong_host_rule_are_named(built):
    (built / "a").joinpath(next(path.name for path in (built / "a").iterdir() if path.name.startswith("picture"))).unlink()
    answers = {"https://unsplash.com/photos/exampleid?utm_source=siyuan_zhu_profile&utm_medium=referral": Answer(500),
               "https://readmeproject.app/2000-01-01/": Answer(200, {}, b"not found"), "https://readmeproject.app/.git/config": Answer(200)}
    result = check_site("https://readmeproject.app", ["2030-02-04", "2030-02-03"], served(built, **answers))
    joined = " | ".join(result.failures)
    assert "picture." in joined and "unsplash.com/photos/exampleid" in joined and "does not lead to the front page" in joined and "hidden file" in joined


def test_a_page_that_does_not_answer_is_named(built):
    result = check_site("https://readmeproject.app", ["2030-02-04", "2030-02-03"], served(built, **{"https://readmeproject.app/2030-02-03/": Answer(500)}))
    assert "/2030-02-03/: the page answers 500" in result.failures


# A template with two sealed files, as engrave_night() writes them (point 4)

SEALED = TemplateKind(name="drawing.bin", version=1, longest=5000, seal="DRAWN", companion="drawing-ink.webp")
BODY, INK = bytes(range(200)), b"RIFF-invented-ink-picture"


def sealed(night="2030-02-03", body=BODY, ink=INK, magic=b"DRAWN1\0\0"):
    """An invented pair in the layout of the drawing's seal: the magic and version (8 bytes), the file's length and checksum, the ink's length and
    checksum (4 x 4 bytes, little-endian), the night (16 bytes), then the body."""
    head = magic + struct.pack("<4I", 40 + len(body), zlib.crc32(body), len(ink), zlib.crc32(ink)) + night.encode().ljust(16, b"\0")
    return SealedFiles(head + body, ink)


def sealed_arguments(given):
    return {"templates": {"2030-02-03": given}, "kinds": {"S1_PLATE": SEALED}}


def test_the_two_sealed_files_of_a_night_stand_in_the_drawing_s_place_and_the_photograph_stays_under_them(tmp_path, plates):
    given = sealed()
    report = build_site([night()], plates, tmp_path / "site", **sealed_arguments(given))
    folder = tmp_path / "site/2030-02-03"
    html = (folder / "index.html").read_text("utf-8")
    data, ink = marked(folder, "drawing.bin"), marked(folder, "drawing-ink.webp")
    assert data.read_bytes() == given.data and ink.read_bytes() == given.ink
    built = Page(html)
    assert built.all("html")[0]["data-picture"] == "template" and "data-fallback" not in built.all("html")[0]
    figure = built.all("figure")[0]
    assert figure == {"data-file": f"/2030-02-03/{data.name}", "data-ink": f"/2030-02-03/{ink.name}", "data-night": "2030-02-03"}
    assert "images.unsplash.com" in html
    assert report.pictures["2030-02-03"]["template"] == "drawing.bin" and report.pictures["2030-02-03"]["reason"] is None
    assert report.pictures["2030-02-03"]["bytes"] > len(given.data) + len(given.ink)


def test_the_sealed_files_count_whole_as_sent_however_well_they_would_pack(tmp_path, plates):
    plain = build_site([night()], plates, tmp_path / "plain", **sealed_arguments(sealed())).pictures["2030-02-03"]
    zeros = build_site([night()], plates, tmp_path / "zeros", **sealed_arguments(sealed(body=bytes(4000)))).pictures["2030-02-03"]
    # The page names the files by their hash, so its packed text may differ by a few bytes.
    assert zeros["disk_bytes"] - plain["disk_bytes"] == 4000 - len(BODY)
    assert abs(zeros["bytes"] - plain["bytes"] - (4000 - len(BODY))) <= 16


@pytest.mark.parametrize("given, reason", [
    (sealed(night="2030-02-04"), "other night"),
    (sealed(magic=b"DRAWN2\0\0"), "other version"),
    (sealed(magic=b"DRAWN0\0\0"), "other version"),
    (sealed(magic=b"STITCH1\0"), "damaged"),
    (SealedFiles(b"too short", INK), "damaged"),
    (SealedFiles(sealed().data[:-7], INK), "cut"),
    (SealedFiles(sealed().data, INK[:-3]), "cut"),
    (SealedFiles(sealed().data[:60] + b"\xff" + sealed().data[61:], INK), "damaged"),
    (SealedFiles(sealed().data, INK[:5] + b"?" + INK[6:]), "damaged"),
    (sealed(body=bytes(6000)), "too long"),
    (drawing(), "damaged"),
])
def test_a_sealed_pair_that_is_cut_damaged_foreign_or_of_another_version_gives_the_photograph_page_and_says_why(given, reason, tmp_path, plates):
    report = build_site([night()], plates, tmp_path / "site", **sealed_arguments(given))
    html = (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")
    assert 'data-picture="photograph"' in html and f'data-fallback="{reason}"' in html and "data-file" not in html
    assert not list((tmp_path / "site/2030-02-03").glob("drawing*"))
    assert report.pictures["2030-02-03"]["reason"] == reason


def test_a_sealed_kind_with_no_files_for_the_night_gives_the_photograph_page(tmp_path, plates):
    report = build_site([night()], plates, tmp_path / "site", templates={}, kinds={"S1_PLATE": SEALED})
    assert report.pictures["2030-02-03"]["reason"] == "missing"


def test_a_sealed_pair_for_a_kind_that_is_not_sealed_is_not_taken(tmp_path, plates):
    report = build_site([night()], plates, tmp_path / "site", templates={"2030-02-03": sealed()}, kinds={"S1_PLATE": KIND})
    assert report.pictures["2030-02-03"]["reason"] == "damaged"


# The check reads a page whole; a page names no piece in its title or description; one wording for the credits

def test_the_live_check_reads_a_page_whole_so_that_it_finds_the_music_address_far_down_the_page(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    quiet = type("Quiet", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *_: None})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(quiet, directory=str(tmp_path / "site")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        answer = fetch_over_the_network("GET", f"http://127.0.0.1:{server.server_address[1]}/2030-02-03/index.html", {})
    finally:
        server.shutdown()
        server.server_close()
    page = (tmp_path / "site/2030-02-03/index.html").read_bytes()
    assert page.index(b"<audio") > 2048 and answer.status == 200 and answer.body == page
    assert (MUSIC_ADDRESS, "music") in _Addresses(answer.body.decode("utf-8")).found


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_title_and_the_description_never_name_the_piece(template):
    html = night_html(read_night(night(template)), Files(), False)
    head = html.split("<main>")[0]
    assert "<title>Lantern · 3 February 2030</title>" in head
    assert '<meta name="description" content="Lantern. A light kept for whoever comes late.">' in head
    assert "The Door Left Open" not in head and "Sample Ensemble" not in head


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_music_credit_is_the_last_row_of_the_credits_so_that_its_kept_space_falls_at_the_foot(template):
    credits = re.search(r'<dl id="credits">(.*?)</dl>', night_html(read_night(night(template)), Files(), False), re.S)[1]
    assert credits.index("Photograph") < credits.index('class="music-credit"') and credits.rstrip().endswith("</div>")
    assert credits.count('class="music-credit"') == 1 and credits.rindex("<div") == credits.index('<div class="music-credit">')


# The check of a built site, second reading: fonts, the two files of a drawn picture, the host's headers, a missing file, one lost request

def lost_once(fetch, address):
    """The same answers, but the first request to one address is lost."""
    calls = []

    def wrapped(method, asked, headers):
        if asked == address and not calls:
            calls.append(asked)
            return Answer(0)
        return fetch(method, asked, headers)
    return wrapped


def test_one_lost_request_names_nothing_and_two_name_the_dead_music(built):
    base = "https://readmeproject.app"
    once = check_site(base, ["2030-02-04", "2030-02-03"], lost_once(served(built), MUSIC_ADDRESS))
    assert once.failures == [] and once.dead_music == []
    twice = check_site(base, ["2030-02-04", "2030-02-03"], served(built, **{MUSIC_ADDRESS: Answer(0)}))
    assert twice.dead_music == ["2030-02-03"]
    page = check_site(base, ["2030-02-04", "2030-02-03"], lost_once(served(built), base + "/2030-02-03/"))
    assert page.failures == []


def test_a_font_that_the_stylesheet_names_and_does_not_get_is_named(built):
    css = next((built / "a").glob("page.*.css")).read_text("utf-8")
    font = re.search(r"url\((/a/[^)]+\.woff2)\)", css)[1]
    assert check_site("https://readmeproject.app", ["2030-02-04", "2030-02-03"], served(built)).failures == []
    result = check_site("https://readmeproject.app", ["2030-02-04", "2030-02-03"], served(built, **{"https://readmeproject.app" + font: Answer(404)}))
    assert any(font in failure and "404" in failure for failure in result.failures)


def test_the_two_files_of_a_drawn_picture_are_opened_and_the_missing_one_is_named(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site", **sealed_arguments(sealed()))
    base = "https://readmeproject.app"
    assert check_site(base, ["2030-02-03"], served(tmp_path / "site")).failures == []
    ink = marked(tmp_path / "site/2030-02-03", "drawing-ink.webp").name
    result = check_site(base, ["2030-02-03"], served(tmp_path / "site", **{base + f"/2030-02-03/{ink}": Answer(404)}))
    assert any(ink in failure and "404" in failure for failure in result.failures)


@pytest.mark.parametrize("header", ["content-security-policy", "x-content-type-options", "referrer-policy", "content-type", "cache-control"])
def test_a_page_without_one_of_the_host_s_headers_is_named(built, header):
    base = "https://readmeproject.app"
    answer = served(built)("GET", base + "/2030-02-03/", {})
    kept = {name: value for name, value in answer.headers.items() if name != header}
    result = check_site(base, ["2030-02-03"], served(built, **{base + "/2030-02-03/": Answer(200, kept, answer.body)}))
    assert any(failure.startswith("/2030-02-03/") for failure in result.failures)


def test_a_missing_file_that_leads_home_is_named(built):
    base = "https://readmeproject.app"
    fetch = served(built, **{base + "/a/missing.js": Answer(302, {"location": "/", "cache-control": "no-store"})})
    assert any("missing file" in failure for failure in check_site(base, ["2030-02-03"], fetch).failures)


# The press, the first load and the paper

def test_a_press_while_the_mark_shows_pause_stops_the_sound_whatever_the_clock_says():
    assert "if (state === 'plays') { stop(); audio.pause(); }" in SCRIPT and "if (sounding()) { stop()" not in SCRIPT


def test_a_browser_that_offers_nothing_before_a_press_gets_one_load_and_then_the_metadata_decides():
    assert "const ask = () =>" in SCRIPT and SCRIPT.count("audio.load();") == 2 and "audio.readyState >= 1" in SCRIPT
    assert "fetch(" not in SCRIPT and "Range" not in SCRIPT and "XMLHttpRequest" not in SCRIPT


def test_the_ground_changes_colour_in_a_slow_step_because_the_page_sets_the_ready_class():
    assert "root.classList.add('ready')" in SCRIPT and "html.ready{transition:background-color 1.6s" in STYLE


def test_on_paper_the_lettering_that_stood_on_the_photograph_stands_below_it():
    _, blocks = _split_media(STYLE)
    paper = " ".join(body for query, body in blocks if query.replace(" ", "") == "@mediaprint")
    assert '[data-layout="photo"] .word,[data-layout="photo"] .phrase{position:static!important' in paper


# The bar and the credits as the owner chose them (the drawn pages)

def test_the_bar_is_as_tall_as_the_chosen_one_and_stands_8_px_below_its_title():
    outside, _ = _split_media(STYLE)
    assert '"mark track time" 20px/' in outside and "row-gap:8px" in outside.split(".bar{")[1].split("}")[0]
    assert ".track svg{position:absolute;left:0;right:0;top:12px;width:100%;height:20px" in outside
    assert ".time{grid-area:time;display:grid;font:500 max(15px,.85em)/1 Corm" in outside and "width:max(13px,.74em);height:max(14px,.8em)" in outside


def test_the_credits_are_set_in_the_chosen_small_capitals():
    outside, _ = _split_media(STYLE)
    footer = next(rule for rule in outside.split("\n") if rule.startswith("footer{display:flex"))
    assert "font:500 13px/1.5 Darker" in footer and "letter-spacing:.07em" in footer and "text-transform:uppercase" in footer


# Nothing is laid out until the whole page has come (the layout shift of 0.0725 seen in 5 of 16 loads came from a first layout of half a page)

@pytest.mark.parametrize("template", TEMPLATES)
def test_nothing_is_laid_out_until_the_whole_page_has_come(template):
    html = night_html(read_night(night(template)), Files(), False)
    head, body = html.split("<main>")
    assert 'rel="expect"' not in head
    assert body.count('id="end"') == 1 and body.index("</footer>") < body.index('id="end"')
    assert "<script" not in body.split('id="end"')[0]


def test_the_style_holds_the_page_back_until_its_last_element_has_come():
    outside, _ = _split_media(STYLE)
    assert "html:not(:has(#end)) body>*{display:none}" in outside


def test_the_figure_keeps_the_photograph_s_shape_before_the_photograph_has_come():
    outside, _ = _split_media(STYLE)
    assert "figure{grid-area:photo;margin:0;width:100%;aspect-ratio:var(--ar)}" in outside
    assert "figure img,figure .blank{display:block;width:100%;height:100%;object-fit:cover" in outside
    assert '[data-photo="plate"] figure{aspect-ratio:auto}' in outside and "style.width" not in PICTURE


# The privacy statement (Jamendo's API terms, 3.1: a transparent privacy policy that informs the users)

PRIVACY_LINES_WITH_MUSIC = ("Page · Hostinger", "Photograph · Unsplash", "Music · Jamendo", "Each sees your IP address. The site counts nothing.")
PRIVACY_LINES_WITHOUT_MUSIC = ("Page · Hostinger", "Photograph · Unsplash", "Each sees your IP address. The site counts nothing.")
PRIVACY_WITH_MUSIC = " ".join(PRIVACY_LINES_WITH_MUSIC)
PRIVACY_WITHOUT_MUSIC = " ".join(PRIVACY_LINES_WITHOUT_MUSIC)


# Set as a night page without its picture (the owner's pick, 20 Dec 2026, 22:36: "P3: night page, no picture"): the companies stand as the credits,
# one item each, and what they see as the phrase, one piece for each sentence.
@pytest.mark.parametrize("music", [True, False])
def test_the_privacy_text_is_one_line_for_each_company_and_one_for_what_they_see(music, tmp_path, plates):
    build_site([night() if music else silent()], plates, tmp_path / "site")
    html = (tmp_path / "site/privacy/index.html").read_text("utf-8")
    body = re.search(r"<main>(.*?)</main>", html, re.S)[1]
    assert re.fullmatch(r'<h1>Privacy</h1><ul class="src" role="list">(<li>[^<]+</li>)+</ul><p class="say"><span>[^<]+</span> <span>[^<]+</span></p>', body), body
    lines = PRIVACY_LINES_WITH_MUSIC if music else PRIVACY_LINES_WITHOUT_MUSIC
    assert re.findall(r"<li>([^<]+)</li>", body) == list(lines[:-1])
    assert re.findall(r"<span>([^<]+)</span>", body) == ["Each sees your IP address.", "The site counts nothing."]
    assert re.search(r'<footer><div class="way"><a id="back" href="/">Back to the edition</a></div></footer>', html)


def test_the_privacy_page_is_laid_out_as_a_night_page_without_its_picture(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    css = next((tmp_path / "site/a").glob("page.*.css")).read_text("utf-8")
    note = "\n".join(line for line in css.splitlines() if '[data-layout="note"]' in line)
    assert '"date" auto "say" auto "src" auto "way" auto' in note
    assert re.search(r'\[data-layout="note"\] \.say\{[^}]*font:400 var\(--phrase\)/1\.28 Corm', note)
    assert re.search(r'\[data-layout="note"\] \.src\{[^}]*text-transform:uppercase', note)
    assert "34em" not in note  # the one plain column is gone


@pytest.mark.parametrize("template", TEMPLATES)
def test_a_night_without_music_names_no_privacy_link_unless_the_builder_is_asked_for_it(template):
    html = night_html(read_night(silent(template)), Files(), False)
    way = re.search(r'<div class="way">(.*?)</div>', re.search(r"<footer>(.*?)</footer>", html, re.S)[1], re.S)[1]
    assert re.fullmatch(r'<a id="back" href="[^"]+">Back to the edition</a>', way)
    assert "/privacy/" not in html and 'id="privacy"' not in html


@pytest.mark.parametrize("template", TEMPLATES)
def test_asked_for_it_every_page_has_a_quiet_privacy_link_beside_the_way_back(template):
    footer = re.search(r"<footer>(.*?)</footer>", night_html(read_night(silent(template)), Files(), False, privacy_link=True), re.S)[1]
    way = re.search(r'<div class="way">(.*?)</div>', footer, re.S)[1]
    assert re.fullmatch(r'<a id="back" href="[^"]+">Back to the edition</a><a id="privacy" href="/privacy/\?from=2030-02-03">Privacy</a>', way)
    assert "Photograph:" in footer and footer.index("Photograph:") < footer.index('class="way"')


@pytest.mark.parametrize("music", [True, False])
@pytest.mark.parametrize("privacy_link", [None, False, True])
def test_the_privacy_page_stays_on_the_site_and_the_link_follows_the_music_unless_told(privacy_link, music, tmp_path, plates):
    build_site([night() if music else silent()], plates, tmp_path / "site", privacy_link=privacy_link)
    page = (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")
    linked = music if privacy_link is None else privacy_link
    assert (tmp_path / "site/privacy/index.html").is_file()
    assert ('href="/privacy/?from=2030-02-03"' in page) is linked and ('href="/privacy/?from=2030-02-03"' in (tmp_path / "site/index.html").read_text("utf-8")) is linked


@pytest.mark.parametrize("music", [True, False])
def test_the_command_links_the_privacy_page_on_music_nights_unless_told(music, tmp_path, plates):
    records = tmp_path / "records"
    records.mkdir()
    (records / "2030-02-03.json").write_text(json.dumps(night() if music else silent()))
    for name, extra, linked in (("plain", [], music), ("always", ["--privacy-link", "always"], True), ("never", ["--privacy-link", "never"], False)):
        assert main(["--records", str(records), "--plates", str(plates), "--out", str(tmp_path / name), *extra]) == 0
        assert ('href="/privacy/?from=2030-02-03"' in (tmp_path / name / "2030-02-03/index.html").read_text("utf-8")) is linked


def privacy_text(site):
    html = (site / "privacy/index.html").read_text("utf-8")
    body = re.sub(r"<h1>.*?</h1>", "", re.search(r"<main>(.*?)</main>", html, re.S)[1], flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", body).split()), html


def test_the_privacy_page_says_the_text_with_music_when_any_page_has_music(tmp_path, plates):
    build_site([night(), silent("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    text, html = privacy_text(tmp_path / "site")
    assert text == PRIVACY_WITH_MUSIC
    assert "<title>Privacy</title>" in html and '<h1>Privacy</h1>' in html


def test_the_privacy_page_says_the_text_without_music_when_no_page_has_music(tmp_path, plates):
    build_site([silent(), silent("S1_FRAME", "2030-02-04")], plates, tmp_path / "site")
    assert privacy_text(tmp_path / "site")[0] == PRIVACY_WITHOUT_MUSIC
    build_site([night()], plates, tmp_path / "gone", without_music=["2030-02-03"])
    assert privacy_text(tmp_path / "gone")[0] == PRIVACY_WITHOUT_MUSIC


def test_the_privacy_page_is_plain_with_no_photograph_no_bar_one_small_script_and_the_way_back(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    html = privacy_text(tmp_path / "site")[1]
    built = Page(html)
    assert not built.all("img") and not built.all("audio") and not built.all("button")
    # One script of our own, which only finds the way back to the night the page was opened from (privacy.js); no script in the page itself.
    (script,) = built.all("script")
    assert re.fullmatch(r"/a/privacy\.[0-9a-f]{10}\.js", script["src"]) and (tmp_path / "site" / script["src"][1:]).is_file()
    assert "<script>" not in html
    assert built.all("html")[0]["data-layout"] == "note" and built.all("html")[0].get("data-picture") is None
    assert [link["href"] for link in built.all("a")] == ["/"]
    assert '<i id="end" hidden></i>' in html and "Back to the edition" in html


def test_the_check_of_a_built_site_opens_the_privacy_page_and_names_one_that_is_missing_or_wrong(built):
    base = "https://readmeproject.app"
    assert check_site(base, ["2030-02-04", "2030-02-03"], served(built)).failures == []
    (built / "privacy/index.html").unlink()
    gone = check_site(base, ["2030-02-04", "2030-02-03"], served(built))
    assert any(failure.startswith("/privacy/") for failure in gone.failures)


def test_the_check_names_a_privacy_page_whose_text_does_not_match_the_music_of_the_site(built):
    base = "https://readmeproject.app"
    page = built / "privacy/index.html"
    page.write_text(page.read_text("utf-8").replace("<li>Music · Jamendo</li>", ""), "utf-8")
    result = check_site(base, ["2030-02-04", "2030-02-03"], served(built))
    assert any("privacy" in failure.lower() and "music" in failure for failure in result.failures)


@pytest.mark.parametrize("path", ["/", "/2030-02-03/", "/privacy/"])
def test_the_check_names_a_page_of_ours_that_sets_a_cookie(built, path):
    base, real = "https://readmeproject.app", served(built)
    page = real("GET", base + path, {})
    cookie = Answer(200, {**page.headers, "Set-Cookie": "visit=1"}, page.body)
    result = check_site(base, ["2030-02-04", "2030-02-03"], served(built, **{base + path: cookie}))
    assert any(failure.startswith(path) and "Set-Cookie" in failure for failure in result.failures)


def test_the_privacy_page_keeps_its_way_back_under_the_companies_on_the_centre_line():
    outside, _ = _split_media(STYLE)
    footer, way = _css_rule(outside, '[data-layout="note"] footer'), _css_rule(outside, '[data-layout="note"] .way')
    assert "grid-area:way" in footer and "text-align:center" in footer and "justify-content:center" in way


# The fault seen in the keys check (Chrome, and Firefox on GitHub): a press on Pause that came a few milliseconds after a press on Play was undone

def test_a_play_that_the_page_itself_asked_for_is_not_taken_for_a_play_by_someone_else_after_a_pause():
    assert "audio.addEventListener('play', () => { if (!wanted && !audio.paused) { start(); show(); } });" in SCRIPT


def test_a_new_press_on_play_does_not_show_plays_from_the_time_the_last_play_moved():
    start = SCRIPT.split("const start = () => {")[1].split("};")[0]
    assert "lastMove = -Infinity;" in start


# A value for "never" must not be a small number: the clock counts from the page's start, so 0 is "a moment ago" in the first seconds of a page

def test_nothing_that_means_never_is_a_small_number_in_the_clock_of_the_page():
    assert "stillSince = now(), lastMove = -Infinity," in SCRIPT
    assert SCRIPT.split("const start = () => {")[1].split("};")[0].count("lastMove = -Infinity;") == 1
    assert SCRIPT.split("const reload = () => {")[1].split("};")[0].count("lastMove = -Infinity;") == 1
    assert "stillSince = -Infinity; check();" in SCRIPT
    assert not re.search(r"(lastMove|stillSince) = 0\b", SCRIPT)


# Second reading: musts and shoulds

def wikimedia_record(date="2030-02-03"):
    record = night(date=date)
    piece = record["piece"] | {"source": "Wikimedia Commons", "url": "https://commons.wikimedia.org/wiki/File:Example.ogg"}
    return record | {"piece": piece, "recording": record["recording"] | {"address": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Example.ogg"}}


def test_a_recording_from_any_host_but_the_one_of_the_music_source_is_refused_and_the_night_keeps_its_page(tmp_path, plates):
    report = build_site([wikimedia_record()], plates, tmp_path / "site")
    html = (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")
    assert report.nights == ["2030-02-03"] and "<audio" not in html and "wikimedia" not in html.lower().replace("commons.wikimedia.org/wiki/file", "")
    rules = (tmp_path / "site/.htaccess").read_text("utf-8")
    assert "wikimedia" not in rules and "media-src 'none'" in rules
    assert privacy_text(tmp_path / "site")[0] == PRIVACY_WITHOUT_MUSIC


def test_the_policy_names_no_media_host_but_the_music_source_s(tmp_path, plates):
    build_site([night(), wikimedia_record("2030-02-04")], plates, tmp_path / "site")
    policy = re.search(r'Content-Security-Policy "([^"]+)"', (tmp_path / "site/.htaccess").read_text("utf-8"))[1]
    assert re.search(r"media-src ([^;]+);", policy)[1] == "https://prod-1.storage.jamendo.com"


def test_the_hosts_own_certificate_folder_is_never_touched_and_every_other_unknown_address_leads_to_the_newest_edition():
    rules = (ASSETS / "htaccess").read_text("utf-8")
    assert rules.index(r"RewriteRule ^\.well-known/ - [L]") < rules.index(r"RewriteRule (^|/)\. - [R=404,L]")
    assert r"RewriteCond %{REQUEST_URI} !\.(js|css|webp|bin|woff2|svg|txt|png|jpg|ico)" + chr(36) in rules
    assert r"RewriteCond %{REQUEST_FILENAME}/index.html !-f" in rules and r"!-d" not in rules


def test_a_second_press_while_the_first_still_loads_does_not_start_the_download_again():
    toggle = SCRIPT.split("const toggle = () => {")[1].split("};")[0]
    assert "else if (stale) { tries = 0; reload(); } else if (broken) { tries = 1; reload(); } else if (!wanted) start();" in toggle


def test_the_credit_row_and_the_bar_go_when_the_recording_answers_with_an_error_and_not_because_it_is_slow():
    outside, _ = _split_media(STYLE)
    assert "html[data-music=gone]:not([data-sound=here]) .music-credit{display:none}" in outside and "html[data-music=gone] .music-credit" not in outside
    assert "{ if (root.dataset.sound === 'here' || root.dataset.music === 'gone') return; root.dataset.begun = ''; root.dataset.sound = 'here'; }" in SCRIPT   # seen in a browser: tests/test_moves_browser, PART=silent
    assert "const gone = () => { if (arrived || started) return; delete root.dataset.sound; root.dataset.music = 'gone'; };" in SCRIPT
    assert "audio.addEventListener('error', gone);" in SCRIPT and "if (audio.error) gone();" in SCRIPT
    assert "setTimeout(gone" not in SCRIPT


# A standstill of the time does not take the Pause away (the three-browser run: plays, paused, plays within 2 s)

def test_once_the_time_has_moved_the_mark_says_pause_until_the_reader_the_browser_or_the_end_stops_it_and_recent_movement_only_decides_about_giving_up():
    assert "const sounding = () => wanted && moved && !audio.paused && !audio.ended;" in SCRIPT
    assert SCRIPT.count("MOVING") == 2 and SCRIPT.count("recent()") == 1 and "const recent = () => now() - lastMove < MOVING;" in SCRIPT
    assert "moved = true;" in SCRIPT and "a standstill does not change what a press does" in SCRIPT
    assert "const was = moved; reload(); moved = was;" in SCRIPT


def _css_rule(css, selector):
    match = re.search(re.escape(selector) + r"\{([^}]*)\}", css)
    assert match, selector
    return match[1]


def _contrast(one, two):
    def light(hex_colour):
        def channel(c):
            c = int(c, 16) / 255
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = (channel(hex_colour[i:i + 2]) for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((light(one), light(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_the_privacy_link_is_set_quieter_than_the_rest_of_the_footer_and_stays_easy_to_press():
    # The owner, 19 Dec 2026, 18:40: the privacy notice quieter and subtler, in the same family.
    css = (ASSETS / "page.css").read_text("utf-8")
    footer = next(rule for rule in re.findall(r"(?:^|\n)footer\{([^}]*)\}", css) if "font:" in rule)
    link = _css_rule(css, "footer #privacy")
    footer_size = float(re.search(r"font:\s*\d+\s+([\d.]+)px", footer)[1])
    size = float(re.search(r"font-size:([\d.]+)px", link)[1])
    assert 11 <= size < footer_size and "font-weight:400" in link
    assert not re.search(r"(?:^|;)color:", link)  # the footer's own quiet colour, which every night's colours keep readable
    assert re.search(r"text-decoration-color:color-mix\(in srgb,currentColor (\d+)%", link) and int(re.search(r"currentColor (\d+)%", link)[1]) < 55
    assert "min-height" not in link  # the footer's 44 px stays


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_privacy_page_reads_quietly_and_still_passes_the_contrast_floor(scheme):
    css = (ASSETS / "page.css").read_text("utf-8")
    # "Privacy" and the companies in the quiet colour, as the date and the credits; the sentence in ink, as the phrase.
    heading, companies, said = (_css_rule(css, f'[data-layout="note"] {part}') for part in ("h1", ".src", ".say"))
    assert "color:var(--quiet)" in heading and "color:var(--quiet)" in companies and "color:var(--ink)" in said
    block = css if scheme == "light" else re.search(r"prefers-color-scheme:dark\)\{:root\{([^}]*)\}", css)[1]
    colours = dict(re.findall(r"--(bg|quiet|ink):(#[0-9a-f]{6})", block))
    assert _contrast(colours["quiet"], colours["bg"]) >= 4.5 and _contrast(colours["ink"], colours["bg"]) >= 4.5


# The facts that the bar gives the browser's media controls on the first play (bar.js), from what the page already shows


def test_the_bar_holds_the_title_the_maker_and_the_word_with_the_date_for_the_media_controls():
    html = night_html(read_night(night()), Files(), True)
    shown = read_night(night())
    (bar,) = Page(html).classed("bar")
    assert bar["data-title"] == str(shown.piece["title"]) and bar["data-artist"] == str(shown.piece["maker"])
    assert bar["data-album"] == re.search(r"<title>(.*?)</title>", html)[1]


@pytest.mark.parametrize("template", TEMPLATES)
def test_a_night_without_music_gives_the_media_controls_nothing(template):
    html = night_html(read_night(silent(template)), Files(), False)
    assert "data-album" not in html and "data-artist" not in html and "bar.js" not in html


def test_the_media_facts_are_not_addresses_and_name_no_artwork(tmp_path, plates):
    build_site([night()], plates, tmp_path / "site")
    html = (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")
    (bar,) = Page(html).classed("bar")
    assert not any(value.startswith(("/", "http")) for name, value in bar.items() if name in ("data-title", "data-artist", "data-album"))
    assert "artwork" not in html


def test_the_check_reads_the_whole_privacy_text_and_not_only_its_first_paragraph(built):
    base = "https://readmeproject.app"
    page = built / "privacy/index.html"
    page.write_text(page.read_text("utf-8").replace("</p></main>", "</p><p>We count you.</p></main>"), "utf-8")
    result = check_site(base, ["2030-02-04", "2030-02-03"], served(built))
    assert any("privacy text" in failure for failure in result.failures)
