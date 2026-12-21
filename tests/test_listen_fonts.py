"""The listening page's fonts are cut once to one fixed set of characters (tools/fonts/cut.py, checked in CI); the whole font stays beside the cut for any other character."""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

import pytest
from PIL import ImageFont

from src.sound import drawn
from src.sound.edition import FONTS as EDITION_FONTS
from src.sound.listen_page import ASSETS, PRIVACY_LINES, _publish_assets, build_site
from tests import listen_records
from tests.shaping import SHAPED

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "src" / "sound" / "assets" / "fonts"
CSS = FONTS.parent / "page.css"
TOP = 0x10FFFF
CUT_PY = ROOT / "tools" / "fonts" / "cut.py"
# name, family, italic, weight, as the stylesheet had them before the cut
CUT = (
    ("corm", "Corm", False, "400 500"), ("corm-italic", "Corm", True, "400 500"), ("darker", "Darker", False, "500"),
    ("instr", "Instr", False, None), ("instr-italic", "Instr", True, None), ("caslon", "Caslon", False, None), ("gloock", "Gloock", False, None),
)
MARCELLUS = "05df3c642b26f4b8c504436fe1e005c7d867858e76720e1b7eaecaa89c4007a7"


def _cut_module():
    spec = importlib.util.spec_from_file_location("fonts_cut", CUT_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CUTTER = _cut_module()


def _kept(name):
    return {c for low, high in CUTTER.kept(name) for c in range(low, high + 1)}


def _fonttools():
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        if os.environ.get("CI"):
            pytest.fail("fonttools is missing in CI, so the cut fonts are not checked")
        pytest.skip("no fonttools here; CI checks the cut fonts")
    return TTFont


def _rules():
    return re.findall(r"@font-face\{([^}]*)\}", CSS.read_text("utf-8"))


def _ranges(text):
    return {c for part in text.split(",") for low, high in [re.fullmatch(r"U\+([0-9A-F]+)(?:-([0-9A-F]+))?", part.strip()).groups()]
            for c in range(int(low, 16), int(high or low, 16) + 1)}


def _pair(name):
    # EntryLabel (page.css) borrows the cut Cormorant for one character, the colon of the credits' labels on a phone: it is not a face of its own.
    rules = [rule for rule in _rules() if (f"url(fonts/{name}.woff2)" in rule or f"url(fonts/{name}-all.woff2)" in rule) and "font-family:EntryLabel" not in rule]
    assert len(rules) == 2, f"{name}: {len(rules)} @font-face rules, two are needed"
    return rules


def test_the_fixed_set_holds_latin_up_to_extended_a_and_general_punctuation():
    wanted = {*range(0x20, 0x7F), *range(0xA0, 0x180), *range(0x2000, 0x2070)}
    for name, *_ in CUT:
        assert wanted <= _kept(name), name
        assert {ord(c) for c in "·′″–—‘’“”…"} <= _kept(name), name


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_cut_font_has_the_whole_font_and_the_cut_as_two_rules(name, family, italic, weight):
    whole, cut = _pair(name)
    for rule in (whole, cut):
        assert f"font-family:{family};" in rule and "font-display:swap" in rule
        assert ("font-style:italic" in rule) == italic
        assert (f"font-weight:{weight}" in rule) == (weight is not None)
    got = [re.search(r"unicode-range:([^;]+)", rule) for rule in (whole, cut)]
    assert all(got), f"{name}: both rules need a unicode-range"
    outside, inside = _ranges(got[0][1]), _ranges(got[1][1])
    assert inside == _kept(name)
    assert not outside & inside, f"{name}: the two ranges overlap"
    assert outside | inside == set(range(TOP + 1)), f"{name}: some character is in neither range"


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_cut_file_is_smaller_than_the_whole_one(name, family, italic, weight):
    whole, cut = FONTS / f"{name}-all.woff2", FONTS / f"{name}.woff2"
    assert whole.is_file(), f"{whole.name} is missing"
    assert cut.is_file(), f"{cut.name} is missing"
    assert cut.stat().st_size < whole.stat().st_size


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_cut_file_keeps_every_character_of_its_set_that_the_whole_font_has(name, family, italic, weight):
    TTFont = _fonttools()
    whole, cut = (set(TTFont(FONTS / f"{name}{tail}.woff2").getBestCmap()) & _kept(name) for tail in ("-all", ""))
    assert {ord(c) for c in "AZaz09.,"} <= cut
    assert cut == whole, f"{name}: lost {sorted(whole - cut)[:10]}"


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_kept_glyph_has_the_same_outline_in_the_cut_and_the_whole_font(name, family, italic, weight):
    TTFont = _fonttools()
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    whole, cut = TTFont(FONTS / f"{name}-all.woff2"), TTFont(FONTS / f"{name}.woff2")

    def outline(font, glyph):
        pen = DecomposingRecordingPen(font.getGlyphSet())
        font.getGlyphSet()[glyph].draw(pen)
        return pen.value

    whole_map, cut_map = whole.getBestCmap(), cut.getBestCmap()
    for char in sorted(cut_map):
        assert outline(cut, cut_map[char]) == outline(whole, whole_map[char]), f"{name}: {hex(char)} drawn differently"
        assert cut["hmtx"][cut_map[char]][0] == whole["hmtx"][whole_map[char]][0], f"{name}: {hex(char)} advance differs"


HINTING = ("fpgm", "cvt ", "prep", "gasp", "hdmx", "LTSH", "VDMX")


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_the_cut_keeps_the_hinting_of_the_whole_font(name, family, italic, weight):
    """Windows renders with TrueType hints: the cut keeps every hinting table and each kept glyph's instructions as the whole font has them."""
    TTFont = _fonttools()
    whole, cut = TTFont(FONTS / f"{name}-all.woff2"), TTFont(FONTS / f"{name}.woff2")
    for table in HINTING:
        if table in whole:
            assert table in cut, f"{name}: the cut lost {table!r}"
            # hdmx, LTSH and VDMX hold one entry for each glyph, so they shrink with the cut; the others must stay byte for byte.
            if table not in {"hdmx", "LTSH", "VDMX"}:
                assert cut[table].compile(cut) == whole[table].compile(whole), f"{name}: {table!r} differs"
    whole_map, cut_map = whole.getBestCmap(), cut.getBestCmap()

    def program(font, glyph):
        found = font["glyf"][glyph]
        return found.program.getBytecode() if hasattr(found, "program") else b""

    instructed = 0
    for char in sorted(cut_map):
        kept = program(cut, cut_map[char])
        assert kept == program(whole, whole_map[char]), f"{name}: {hex(char)} has other instructions"
        instructed += bool(kept)
    assert instructed == sum(bool(program(whole, whole_map[char])) for char in cut_map)


@pytest.mark.parametrize("name", ["instr", "instr-italic", "caslon", "gloock"])
def test_freetype_with_hints_draws_the_cut_as_the_whole_font(name, tmp_path):
    """As Windows draws them: hinted, at a small and a large size, every pixel and every advance the same."""
    TTFont = _fonttools()
    try:
        import freetype
    except ImportError:
        if os.environ.get("CI"):
            pytest.fail("freetype-py is missing in CI, so the hinted cut is not drawn")
        pytest.skip("no freetype-py here; CI draws the hinted cut")

    def drawn_as(tail, size):
        font = TTFont(FONTS / f"{name}{tail}.woff2")
        font.flavor = None
        plain = tmp_path / f"{name}{tail}.ttf"
        font.save(plain)
        face = freetype.Face(str(plain))
        face.set_pixel_sizes(0, size)
        found = []
        for char in "Lantern Proscenium AVWa fi “Ĉeĥio” — déjà":
            face.load_char(char, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_TARGET_NORMAL)
            glyph = face.glyph
            found.append((char, glyph.advance.x, glyph.bitmap_left, glyph.bitmap_top, glyph.bitmap.width, glyph.bitmap.rows, bytes(glyph.bitmap.buffer)))
        return found

    for size in (13, 40):
        assert drawn_as("", size) == drawn_as("-all", size), f"{name} at {size} px"


def _features(font):
    return {record.FeatureTag for table in ("GSUB", "GPOS") if table in font for record in font[table].table.FeatureList.FeatureRecord}


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_the_cut_keeps_kern_liga_and_every_other_layout_feature_of_the_whole_font(name, family, italic, weight):
    """A cut without the combining marks may lose only the features that place marks: no character of its set has a mark to place."""
    TTFont = _fonttools()
    whole, cut = _features(TTFont(FONTS / f"{name}-all.woff2")), _features(TTFont(FONTS / f"{name}.woff2"))
    assert {"kern", "liga"} <= whole, f"{name}: the probe needs kern and liga in the whole font"
    assert {"kern", "liga"} <= cut, name
    allowed = set() if 0x301 in _kept(name) else {"mark", "mkmk"}
    assert whole - cut <= allowed, f"{name}: lost {sorted(whole - cut)}"


@SHAPED
@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_kerned_pairs_and_ligatures_shape_the_same_in_the_cut(name, family, italic, weight):
    whole, cut = _face(name, "-all"), _face(name, "")
    for text in ("AV", "To", "Wa", "LT", "fi", "fl", "ffi", "Ta", "“Lantern”", "Proscenium", "Ĉeĥio"):
        assert cut.getlength(text) == whole.getlength(text), f"{name}: {text}"


def test_marcellus_stays_whole():
    assert hashlib.sha256((FONTS / "marcellus.woff2").read_bytes()).hexdigest() == MARCELLUS
    assert not (FONTS / "marcellus-all.woff2").exists()
    rules = [rule for rule in _rules() if "marcellus" in rule]
    assert len(rules) == 1 and "unicode-range" not in rules[0]


def _face(name, tail):
    font = ImageFont.truetype(str(FONTS / f"{name}{tail}.woff2"), 1000,
                              layout_engine=ImageFont.Layout.RAQM if drawn.can_shape() else ImageFont.Layout.BASIC)
    if name.startswith("corm"):
        font.set_variation_by_axes([400])
    return font


@pytest.mark.parametrize("key", ["corm", "corm_i", "instr", "instr_i", "caslond", "gloock"])
def test_the_drawing_measures_a_rare_character_with_the_whole_font(key):
    """A browser takes a character outside the cut from the whole font, so the drawing must measure it there."""
    euro, rare = chr(0x20AC), chr(0x20AC) + chr(0x2122) + chr(0x1EBF)
    name = EDITION_FONTS[key][2][: -len(".woff2")]
    assert _face(name, "-all").getlength(rare) != _face(name, "").getlength(rare), "the probe must tell the two files apart"
    assert drawn._font(key, 400, 1000).getlength(euro) == _face(name, "-all").getlength(euro)


@SHAPED
@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_kept_character_has_the_same_advance_and_ink_in_the_cut_and_the_whole_font(name, family, italic, weight):
    """Shaped as a browser shapes it: a character that the cut shapes differently must not be in the cut."""
    whole, cut = _face(name, "-all"), _face(name, "")
    for char in sorted(_kept(name)):
        if unicodedata.category(chr(char)) in {"Cc", "Cf", "Zl", "Zp", "Mn"}:
            continue  # nothing to see alone: a control, a format mark, a line break or a mark without its letter
        assert cut.getlength(chr(char)) == whole.getlength(chr(char)), hex(char)
        # Measured without hinting at 1000 px, the ink may differ by a unit of a thousand where a font rounds it.
        assert all(abs(a - b) <= 2 for a, b in zip(cut.getbbox(chr(char), anchor="ls"), whole.getbbox(chr(char), anchor="ls"))), hex(char)


def test_the_check_names_a_missing_file_and_does_not_crash(tmp_path, capsys):
    assert CUTTER.check(tmp_path) == 1
    assert "corm.woff2" in capsys.readouterr().out


def test_the_check_without_a_folder_says_how_to_call_it():
    done = subprocess.run([sys.executable, str(CUT_PY), "--check"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and "usage" in (done.stdout + done.stderr).lower()


# Every character a page can show, against the font that shows it


# The elements set in Corm and not in the page's own face (Darker); the word takes the night's face from night.css.
CORM_PARTS = {"phrase", "title", "time", "say"}
# Attributes whose text a reader may meet: shown in place of a picture, read out, or shown by the bar (data-full) or the system's media controls.
SAID = ("alt", "aria-label", "aria-valuetext", "data-name", "data-full", "data-title", "data-artist", "data-album")
LITERAL = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`")


def _faces():
    """(family, italic) -> the file that the page loads for the fixed set: the cut, or Marcellus, which is whole."""
    faces = {}
    for rule in _rules():
        family, url = re.search(r"font-family:(\w+)", rule)[1], re.search(r"url\(fonts/([\w-]+\.woff2)\)", rule)[1]
        if not url.endswith("-all.woff2"):
            faces[(family, "font-style:italic" in rule)] = url
    return faces


class _Parts(HTMLParser):
    """The text of a page by the face that sets it: 'word', 'corm', 'corm-italic' or 'darker'."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.found = [], {}

    def _add(self, part, text):
        self.found.setdefault(part, []).append(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        part = self.stack[-1] if self.stack else "darker"
        if tag in {"script", "style", "title", "template"}:
            part = None
        elif "word" in classes:
            part = "word"
        elif classes & CORM_PARTS:
            part = "corm-italic" if "data-italic" in attrs else "corm"
        for name in SAID:
            if attrs.get(name):
                self._add("corm" if name == "data-full" else "darker", attrs[name])
        if tag not in {"meta", "link", "img", "source", "br", "input"}:
            self.stack.append(part)

    def handle_endtag(self, tag):
        if tag not in {"meta", "link", "img", "source", "br", "input"} and self.stack:
            self.stack.pop()

    def handle_data(self, data):
        part = self.stack[-1] if self.stack else "darker"
        if part and data.strip():
            self._add(part, data)


def _literals(script):
    """The strings of a shipped script, by face: the clock writes in the bar's time (Corm), everything else in the page's face."""
    found = {}
    for line in script.splitlines():
        part = "corm" if re.search(r"\bclock\s*=", line) else "darker"
        for groups in LITERAL.findall(line):
            found.setdefault(part, []).append("".join(groups))
    return found


def _content(css):
    return re.findall(r"content:\"([^\"]*)\"", css)


def _chars(texts):
    """Each character as written and as the page may set it in capitals (the footer, .caps and an upper word)."""
    return {c for text in texts for c in text + text.upper() if c not in "\n\r\t"}


def _plates(folder, records):
    folder.mkdir(parents=True, exist_ok=True)
    for record in records:
        for theme, ending in (("light", ""), ("dark", "-dark")):
            name = f"{record['date']}{ending}.webp"
            if not (folder / name).is_file():
                (folder / name).write_bytes(name.encode())
            record["plates"][theme] = hashlib.sha256((folder / name).read_bytes()).hexdigest()


def _nights():
    """Every night the repository can build: one invented night of each template, one without music, every night kept in data/listen."""
    records = []
    for day, template in enumerate(listen_records.TEMPLATES, start=1):
        records.append(listen_records.night(template, f"2030-03-{day:02d}"))
    quiet = listen_records.night("S1_PLATE", "2030-03-20") | {"piece": None, "recording": None}
    return records + [quiet, _accented(), _beyond()]


def _accented():
    """An invented night whose every part uses letters beyond ASCII: Latin-1, Extended-A, and letters that some fonts make from a mark."""
    record = listen_records.night("S1_BLEED", "2030-03-21")
    record["word"] = record["lines"]["word"]["text"] = record["piece"]["word"] = "Ĉeĥĝŝ"
    record["phrase"] = "Œuvre déjà vue — ça tient, naïve."
    record["lines"]["phrase"][0]["text"] = record["phrase"]
    record["piece"] |= {"title": "Żółć – Łódź … “Ångström”", "maker": "Dvořák & Ørsted Ensemble"}
    record["photo"]["name"] = "Zoë Ŵyŷ Ğürsel"
    record["recording"]["seconds"] = 3599
    return record


BEYOND = "2030-03-22"


def _beyond():
    """An invented night with characters outside the fixed set: the page takes them from the whole font."""
    record = listen_records.night("S1_SLEEVE", BEYOND)
    record["phrase"] = "A light kept for €5 and a ™."
    record["lines"]["phrase"] = record["lines"]["phrase"][:1]
    record["lines"]["phrase"][0]["text"] = record["phrase"]
    record["piece"]["title"] = "Light at €5™"
    return record


def _kept_nights():
    return sorted((ROOT / "data" / "listen").glob("????-??-??.json"))


def page_texts(site, faces, scripts=()):
    """For every page of a built site: the characters each file must hold. scripts: more shipped scripts to read, such as those of a drawn page."""
    shipped = {path.name: path.read_text("utf-8") for path in (*(site / "a").glob("*.js"), *scripts)}
    styles = "".join(path.read_text("utf-8") for path in (*(site / "a").glob("*.css"), *site.glob("*/night.*.css")))
    from_scripts = {}
    for script in shipped.values():
        for part, texts in _literals(script).items():
            from_scripts.setdefault(part, []).extend(texts)
    # What a script builds from numbers: the bar's clock and spoken time, the date of the way back from the privacy page.
    runtime = {"corm": ["0123456789"], "darker": ["0123456789"]}
    found = {}
    for page in [*site.glob("*/index.html"), site / "privacy" / "index.html"]:
        html = page.read_text("utf-8")
        parts = _Parts()
        parts.feed(html)
        word_face = "darker"
        night_css = next(page.parent.glob("night.*.css"), None)
        if night_css:
            css = night_css.read_text("utf-8")
            word_face = faces[(re.search(r"--wf:(\w+)", css)[1], re.search(r"--ws:(\w+)", css)[1] == "italic")]
        need = {}
        for part, texts in [*parts.found.items(), *from_scripts.items(), *runtime.items(), ("darker", _content(styles))]:
            face = {"word": word_face, "corm": faces[("Corm", False)], "corm-italic": faces[("Corm", True)], "darker": faces[("Darker", False)]}[part]
            need.setdefault(face, set()).update(_chars(texts))
        found[page.relative_to(site).as_posix()] = need
    return found


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The site of every night, and a site of a night without music only: its privacy page has the text for a site without music."""
    tmp_path = tmp_path_factory.mktemp("fonts")
    records = _nights()
    plates = tmp_path / "plates"
    _plates(plates, records)
    for path in _kept_nights():
        records.append(json.loads(path.read_text("utf-8")))
        for ending in ("", "-dark"):
            if (path.with_name(f"{path.stem}{ending}.webp")).is_file():
                (plates / f"{path.stem}{ending}.webp").write_bytes(path.with_name(f"{path.stem}{ending}.webp").read_bytes())
    report = build_site(records, plates, tmp_path / "site")
    assert not report.left_out, report.left_out
    assert len(report.nights) == len(records)
    quiet = build_site([record for record in records if not record["piece"]][:1], plates, tmp_path / "quiet")
    assert not quiet.left_out, quiet.left_out
    # The scripts of a drawn page, as the site ships them.
    (tmp_path / "drawn").mkdir()
    drawn_files = _publish_assets(tmp_path / "drawn", ASSETS, drawn=True)
    return tmp_path, report, [tmp_path / "drawn" / drawn_files[name][1:] for name in ("drawn.js", "engraving.js")]


def _missing(face, chars, TTFont, cache={}):
    """The characters that the page cannot draw: not in the cmap of the file it takes them from (the cut for the fixed set, else the whole
    font), and not made of a letter and marks that are."""
    def cmap(name):
        if name not in cache:
            cache[name] = set(TTFont(FONTS / name).getBestCmap())
        return cache[name]

    stem = face.removesuffix(".woff2")
    lost = []
    for c in chars:
        name = face if stem == "marcellus" or ord(c) in _kept(stem) else f"{stem}-all.woff2"
        if ord(c) not in cmap(name) and not all(ord(d) in cmap(name) for d in unicodedata.normalize("NFD", c)):
            lost.append(c)
    return sorted(lost)


def test_every_character_a_page_can_show_is_in_the_file_that_the_page_loads_for_it(built):
    TTFont = _fonttools()
    folder, report, scripts = built
    faces = _faces()
    texts = page_texts(folder / "site", faces, scripts) | {f"quiet/{page}": need for page, need in page_texts(folder / "quiet", faces).items()}
    assert "privacy/index.html" in texts and "quiet/privacy/index.html" in texts and len(texts) >= len(report.nights) + 3
    assert all(set(PRIVACY_LINES[music][-1]) <= texts[page][faces[("Corm", False)]] for page, music in (("privacy/index.html", True), ("quiet/privacy/index.html", False)))
    wrong, outside = {}, {}
    for page, need in texts.items():
        for face, chars in need.items():
            if lost := _missing(face, chars, TTFont):
                wrong[f"{page} {face}"] = "".join(lost)
            stem = face.removesuffix(".woff2")
            if stem != "marcellus" and (beyond := sorted(c for c in chars if ord(c) not in _kept(stem))):
                outside[f"{page} {face}"] = "".join(beyond)
    assert not wrong, f"characters that no loaded file can draw: {wrong}"
    # Only the invented night that goes beyond the set loads a whole font, and only for the faces that set those characters.
    assert outside == {f"{BEYOND}/index.html corm.woff2": "€™", f"{BEYOND}/index.html darker.woff2": "€™"}, outside


def test_a_character_that_no_file_has_is_caught(built):
    TTFont = _fonttools()
    assert _missing("darker.woff2", {"′", "A"}, TTFont) == ["′"], "Darker has no primes, even whole"
    assert _missing("corm.woff2", {"€", "′", "Ĉ"}, TTFont) == []
    assert _missing("instr.woff2", {chr(0x0E01)}, TTFont) == [chr(0x0E01)]


def test_the_text_that_a_script_writes_is_seen_by_the_check(built):
    """The bar's clock writes primes in Corm and the way back writes a date in Darker: both must reach the check."""
    faces = _faces()
    texts = page_texts(built[0] / "site", faces, built[2])
    night = next(need for page, need in texts.items() if page.startswith("2030-03-01"))
    assert {"′", "″"} <= night[faces[("Corm", False)]]
    assert set("December") <= night[faces[("Darker", False)]] and "B" in night[faces[("Darker", False)]]
    assert {"′", "″"}.isdisjoint(night[faces[("Darker", False)]]), "the clock is set in Corm, and Darker has no primes"


def test_two_nights_load_the_same_font_files(built):
    """The cut is the same file every night, so a returning reader has it already."""
    site, report = built[0] / "site", built[1]
    pages = [site / day / "index.html" for day in report.nights[:2]]
    fonts = [sorted(re.findall(r'href="(/a/[\w.-]+\.woff2)"', page.read_text("utf-8"))) for page in pages]
    assert fonts[0] and set(fonts[0]) & set(fonts[1])
    css = next((site / "a").glob("page.*.css")).read_text("utf-8")
    names = re.findall(r"url\(/a/([\w-]+)\.([0-9a-f]{10})\.woff2\)", css)
    assert {name: mark for name, mark in names} == {name: hashlib.sha256((FONTS / f"{name}.woff2").read_bytes()).hexdigest()[:10] for name, _ in names}
