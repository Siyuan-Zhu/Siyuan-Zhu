"""The night's own fonts: each face cut to the characters of its page, named by night.css after the whole faces, and preloaded."""
import io
import re

from fontTools.ttLib import TTFont

from src.sound.edition import FONTS, read_night
from src.sound.listen_page import ASSETS, build_site, night_faces, shown_characters
from tests.test_listen_page import marked, night, plates  # noqa: F401 (plates is a fixture)


def _site(tmp_path, plates, name="site"):
    out = tmp_path / name
    build_site([night(), night("S1_FRAME", "2030-02-04")], plates, out)
    return out


def _faces(out, date):
    css = marked(out / date, "night.css").read_text("utf-8")
    return re.findall(r"@font-face\{font-family:(\w+);src:url\((/a/[^)]+\.woff2)\)[^}]*unicode-range:([^;}]+)\}", css)


def test_each_page_preloads_its_own_cut_of_each_face_and_names_it_after_the_whole_faces(tmp_path, plates):
    out = _site(tmp_path, plates)
    for date in ("2030-02-03", "2030-02-04"):
        html = (out / date / "index.html").read_text("utf-8")
        preloaded = re.findall(r'<link rel="preload" href="(/a/[^"]+\.woff2)" as="font"', html)
        faces = _faces(out, date)
        assert preloaded and set(preloaded) <= {path for _, path, _ in faces}
        assert len(faces) == len(night_faces(read_night(night("S1_PLATE" if date.endswith("3") else "S1_FRAME", date))))
        for _, path, _ in faces:
            whole = (ASSETS / "fonts" / (path.split("/")[-1].split(".")[0] + ".woff2")).read_bytes()
            assert (out / path[1:]).stat().st_size < len(whole) / 2
    page_css = next((out / "a").glob("page.*.css")).read_text("utf-8")
    assert page_css.count("@font-face") == 8


def test_the_cut_keeps_every_character_of_the_page_in_both_cases_and_the_clock():
    characters = shown_characters('<h1 class="word" data-upper>Lantern</h1><img alt="Photo by Zoë"><span class="time">3′43″</span>')
    for each in "LANTERNlantern0123456789′″ZOËzoë·“”":
        assert each in characters, each
    assert "\n" not in characters


def test_the_cut_keeps_the_axes_the_features_and_the_widths_of_the_whole_face(tmp_path, plates):
    out = _site(tmp_path, plates)
    whole = TTFont(io.BytesIO((ASSETS / "fonts" / "corm.woff2").read_bytes()))
    cut_path = next(path for family, path, _ in _faces(out, "2030-02-03") if path.split("/")[-1].startswith("corm."))
    cut = TTFont(io.BytesIO((out / cut_path[1:]).read_bytes()))
    assert [axis.axisTag for axis in cut["fvar"].axes] == [axis.axisTag for axis in whole["fvar"].axes]
    features = lambda font: {record.FeatureTag for record in font["GSUB"].table.FeatureList.FeatureRecord}
    assert {"lnum", "tnum"} <= features(cut) and features(cut) <= features(whole)
    for each in "Lantern The Door Left Open 0123456789":
        name_whole, name_cut = whole.getBestCmap()[ord(each)], cut.getBestCmap()[ord(each)]
        assert whole["hmtx"][name_whole][0] == cut["hmtx"][name_cut][0], each


def test_two_builds_give_the_same_fonts_byte_for_byte(tmp_path, plates):
    first, second = _site(tmp_path, plates, "one"), _site(tmp_path, plates, "two")
    names = lambda out: sorted(path.name for path in (out / "a").glob("*.woff2"))
    assert names(first) == names(second)
    assert all((first / "a" / name).read_bytes() == (second / "a" / name).read_bytes() for name in names(first))


def test_a_character_outside_the_cut_falls_back_to_the_whole_face():
    css = (ASSETS / "page.css").read_text("utf-8")
    assert all(f"url(fonts/{file})" in css for _, _, file in FONTS.values())
