"""The listening page: one night to HTML and style, and the folder that is uploaded."""
import hashlib
from html import escape
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from src.sound.edition import read_night
from src.sound.listen_page import ASSETS, SITE, build_site, main, night_css, night_html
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
    assert "controls" in audio and "autoplay" not in audio and audio["preload"] == "none"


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
    text = "".join(page(night(template)).text)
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
    assert built.all("audio")[0]["aria-label"] == "“The Door Left Open” played by Sample Ensemble"


def test_the_licence_s_title_is_in_the_credit_also_without_a_script():
    title, = page(night()).classed("ctitle")
    assert "hidden" not in title


def test_the_finished_plate_does_not_repeat_the_words_to_a_listener():
    waiting = night_html(read_night(night()), Files(), True).split('<template class="still">')[1].split("</template>")[0]
    assert 'alt=""' in waiting and "Lantern" not in waiting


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
    assert (asked["w"], asked["h"], asked["fit"], asked["ixid"]) == (["2080"], ["1386"], ["crop"], [IXID])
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
    assert (out / "2030-02-03/plate-dark.webp").read_bytes() == b"2030-02-03-dark.webp"
    assert (out / "2030-02-04/plate-dark.webp").read_bytes() == b"2030-02-04-dark.webp"


def test_every_file_a_page_names_is_in_the_folder_and_nothing_else_is(tmp_path, plates):
    out = tmp_path / "site"
    build_site([night(), night("S1_FRAME", "2030-02-04")], plates, out)
    named = set()
    for path in [*out.rglob("*.html"), *out.rglob("*.css")]:
        text = path.read_text("utf-8")
        named |= set(re.findall(r'(?:href|src|srcset)="(/[^"]+[^"/])"', text)) | set(re.findall(r"url\((/[^)]+)\)", text))
    files = {"/" + str(path.relative_to(out)) for path in out.rglob("*") if path.is_file()}
    assert named <= files
    unnamed = {name for name in files - named if not name.startswith("/fonts/OFL-") and not name.endswith("index.html")}
    assert unnamed == {"/.htaccess", "/404.html", "/LICENCES.txt"}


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


def test_a_browser_keeps_only_files_whose_name_changes_with_their_content(tmp_path, plates):
    out = tmp_path / "site"
    build_site([night()], plates, out)
    rules = (out / ".htaccess").read_text("utf-8")
    kept = {}
    for pattern, value in re.findall(r'<FilesMatch "([^"]+)">\s*Header set Cache-Control "([^"]+)"', rules):
        for path in out.rglob("*"):
            if path.is_file() and re.search(pattern, path.name):
                kept[str(path.relative_to(out))] = value
    assert kept["index.html"] == kept["2030-02-03/index.html"] == kept["2030-02-03/night.css"] == kept["2030-02-03/plate.webp"] == "no-cache"
    assets = list((out / "a").iterdir())
    assert assets and all(kept[f"a/{path.name}"] == "public, max-age=31536000, immutable" for path in assets)
    assert "ErrorDocument 404 /404.html" in rules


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
    assert r"RewriteRule (^|/)\.git - [R=404,L]" in (tmp_path / "site/.htaccess").read_text("utf-8")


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
DATED_TEMPLATES = {"S1_SLEEVE", "S1_WALL", "S1_ENTRY"}


def expected_links(template, music):
    """Every link of a page, in order. Only a night with music has a link to a recording's source or a licence."""
    credit = [PHOTO_PAGE] if template in DATED_TEMPLATES else [PROFILE, PHOTO_PAGE]
    return ([PROFILE] if template in DATED_TEMPLATES else []) + ([TRACK, TRACK, LICENCE] if music else []) + credit + [EDITION_LINK]


# What each page says besides the night's own words, which are shown here as {word}, {title} and so on.
RECORD_WORDS = [("The Door Left Open", "{title}"), ("Sample Ensemble", "{maker}"), ("Avery Example", "{photographer}"), ("3 February 2030", "{date}"),
                ("A light kept for whoever comes late", "{phrase}"), ("A light kept", "{phrase}"), ("for whoever comes late", "{phrase}"),
                ("Lantern", "{word}"), ("3′43″", "{length}")]
FIXED_WORDS = {
    (True, False): [".", "0 seconds of 3 minutes 43 seconds", "Back to the edition", "CC BY 3.0", "Jamendo", "Music", "Music for this edition",
                    "Photograph", "Play “{title}” by {maker}", "Position in the piece", "This photograph on Unsplash", "Unsplash",
                    "{title} · {word}", "{word}. {phrase}. Music: {title}, by {maker}.", "·", "·", "·", "·",
                    "“{title}” by {maker}", "“{title}” by {maker}"],
    (True, True): [".", "0 seconds of 3 minutes 43 seconds", "Back to the edition", "CC BY 3.0", "Jamendo", "Music", "Music for this edition",
                   "Photograph", "Photograph by {photographer}", "Photograph by {photographer}, on Unsplash", "Play “{title}” by {maker}",
                   "Position in the piece", "on Unsplash", "{title} · {word}", "{word}. {phrase}. Music: {title}, by {maker}.", "·", "·", "·",
                   "“{title}” by {maker}", "“{title}” by {maker}"],
    (False, False): [".", "Back to the edition", "Photograph", "This photograph on Unsplash", "Unsplash", "{word} · {date}", "{word}. {phrase}.", "·"],
    (False, True): [".", "Back to the edition", "Photograph", "Photograph by {photographer}", "Photograph by {photographer}, on Unsplash",
                    "on Unsplash", "{word} · {date}", "{word}. {phrase}."],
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
    assert [attributes["href"] for attributes in built.all("a")] == expected_links(template, music)
    assert fixed_words(record) == sorted(FIXED_WORDS[music, template in DATED_TEMPLATES])


def test_the_not_found_page_has_one_link_and_these_words():
    built = Page((ASSETS / "404.html").read_text("utf-8"))
    assert [attributes["href"] for attributes in built.all("a")] == ["/"]
    assert [text.strip() for text in built.text if text.strip()] == ["Page not found", "There is no page here.", "Go to the latest edition"]


REFUSED = r"mailto:|sendBeacon|fetch\(|XMLHttpRequest|Set-Cookie"


def test_the_site_sells_nothing_offers_nothing_and_counts_nobody(tmp_path, plates):
    records = [(silent if number % 2 else night)(template, f"2030-03-{number:02d}") for number, template in enumerate(TEMPLATES, 1)]
    for record in records:
        for ending in ("", "-dark"):
            (plates / f"{record['date']}{ending}.webp").write_bytes(f"{record['date']}{ending}.webp".encode())
    build_site(records, plates, tmp_path / "site")
    pages = [path for path in (tmp_path / "site").rglob("*") if path.suffix in {".html", ".js", ".css", ".svg"} or path.name in {"LICENCES.txt", ".htaccess"}]
    assert len([path for path in pages if path.name == "index.html"]) == len(records) + 1
    assert {path.suffix for path in pages} >= {".html", ".js", ".css", ".svg", ".txt", ""}
    for path in pages:
        text = path.read_text("utf-8")
        assert not re.search(OFFERS, text, re.I), path
        assert not re.search(REFUSED, text, re.I), path
        assert {urlsplit(address).netloc for address in re.findall(r"https?://[^\s\"'<>);]+", text)} <= OUTSIDE, path
    for record in records:
        built = Page((tmp_path / "site" / record["date"] / "index.html").read_text("utf-8"))
        assert [attributes["href"] for attributes in built.all("a")] == expected_links(record["template"], bool(record["piece"]))
    front = Page((tmp_path / "site/index.html").read_text("utf-8"))
    assert [attributes["href"] for attributes in front.all("a")] == expected_links(records[-1]["template"], bool(records[-1]["piece"]))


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
@pytest.mark.parametrize("template", ["S1_PLATE", "S1_SLEEVE"])
def test_the_footer_says_exactly_this(template, music):
    html = night_html(read_night(night(template) if music else silent(template)), Files(), False)
    footer = re.search(r"<footer>(.*?)</footer>", html, re.S)[1]
    text = " ".join(re.sub(r"<[^>]+>", " ", footer).split())
    dated = template in DATED_TEMPLATES
    expected = [] if dated else ["3 February 2030"]
    expected += ["Music The Door Left Open · Sample Ensemble · Jamendo · CC BY 3.0"] if music else []
    expected += ["Photograph on Unsplash" if dated else "Photograph Avery Example · Unsplash", "Back to the edition"]
    assert text == " ".join(expected)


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


def test_without_text_box_the_phrase_of_an_entry_keeps_its_hanging_indent():
    # A block before the first line takes the line's text-indent away, and the phrase then runs over the word.
    entry = night_css(read_night(night("S1_ENTRY")))
    fallback = entry.split("@supports not (text-box:trim-both cap alphabetic){")[1]
    assert re.search(r"\.phrase\{margin:-[\d.]+em 0 -[\d.]+em\}", fallback) and ".phrase::" not in fallback
    assert ".phrase::before{margin-bottom:-" in night_css(read_night(night("S1_SLEEVE")))
    page_css = (ASSETS / "page.css").read_text("utf-8")
    assert '[data-layout="entry"] .phrase::before,[data-layout="entry"] .phrase::after{content:none}' in page_css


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


def test_the_not_found_page_leads_to_the_latest_edition_and_promises_no_music(tmp_path, plates):
    build_site([silent()], plates, tmp_path / "site")
    missing = (tmp_path / "site/404.html").read_text("utf-8")
    assert '<a href="/">Go to the latest edition</a>' in missing and "music" not in missing
