"""Build the listening pages: one static page for each edition, with or without music.

A page shows its edition again in live type, in the edition's own template. When the edition has
a piece of music, the page adds one bar that plays the piece when the reader presses it. An edition
without music gets the same page with no bar, no music credit and no sound host. A record that
fails a check is left out and named in the report, never half built.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import datetime
import hashlib
from html import escape
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Iterable, Mapping, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from src.sound.edition import FONTS, GRID, PHOTO_HOST, Line, Night, contrast
from src.sound.handover import check_record

SITE = "https://readmeproject.app"
EDITION = "https://github.com/Siyuan-Zhu"
ASSETS = Path(__file__).parent / "assets"
PHOTO_WIDTHS = (1040, 2080)
SMALL_FONT = "darker.woff2"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
# Bar 3 draws the recording's loudness, 2 is a plain line, 1 sets everything on one line.
BARS = {"S1_PLATE": 3, "S1_WALL": 3, "S1_BLEED": 3, "S1_SLEEVE": 2, "S1_ENTRY": 1, "S1_FRAME": 1, "S1_SUBTITLE": 1, "S1_CAESURA": 1}
# These templates print the date and the photographer's name on the plate, so the credits leave them out.
DATED = {"S1_SLEEVE", "S1_WALL", "S1_ENTRY"}
# Line heights of the word and the phrase in page.css.
WORD_RATIO, PHRASE_RATIO = 1.04, 1.28
WAITING_GROUNDS = ("#1c1c1c", "#f2f2f2")
# The photograph's greatest width on the page, in CSS pixels.
SHOWN_WIDTH = {"plate": 1040, "entry": 1040, "sleeve": 980, "wall": 800, "bleed": 1296, "photo": 1296}


@dataclass
class SiteReport:
    nights: list[str] = field(default_factory=list)
    left_out: list[tuple[str, str]] = field(default_factory=list)


# The night's stylesheet


def _short(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _unit(night: Night) -> tuple[float, float]:
    """The width of the edition's unit on its grid, and that width over the unit's whole height."""
    if night.layout == "wall":
        return 1056, 1056 / (night.photo_height + 122)
    if night.layout in {"photo", "bleed"}:
        return GRID, GRID / night.photo_height
    below = 271 if night.layout == "sleeve" else 171 + 0.66 * night.word_line.size + 0.618 * night.phrase_lines[0].size
    return night.photo_width, night.photo_width / (night.photo_height + below)


def _theme(colours: Mapping[str, str | None]) -> str:
    values = {"bg": colours["bg"], "bg2": colours["bg_play"], "ink": colours["ink"], "quiet": colours["quiet"],
              "accent": colours["accent"], "word": colours["word"] or colours["ink"]}
    return ";".join(f"--{name}:{value}" for name, value in values.items())


def _on_photograph(name: str, line: Line, height: float, line_height: float, smallest: int | None, colour: str) -> str:
    """A line where the edition measured it, as a share of the photograph, so that it scales with it."""
    size = f"calc(var(--u)*{_short(line.size)})"
    side, distance = ("right", GRID - line.x) if line.align == "right" else ("left", line.x)
    rules = [f"top:{_short((line.base - line.cap) / height * 100)}%", f"{side}:{_short(distance / GRID * 100)}%", f"color:{colour}", f"text-align:{line.align}",
             f"font-size:max({smallest}px,{size})" if smallest else f"font-size:{size}", f"line-height:{_short(line_height / line.size)}"]
    if line.align == "center":
        rules.append("transform:translateX(-50%)")
    selector = f'[data-layout="photo"] .{name}'
    return f"{selector}{{{';'.join(rules)}}}\n"


def _trim(name: str, line: Line, ratio: float, hanging: bool = False) -> str:
    """What text-box:trim-both cuts, as negative margins, for browsers that do not know it."""
    half, shift = ratio / 2, (line.ascent - line.descent) / 2 / line.size
    over, under = half + shift - line.cap / line.size, half - shift
    if hanging:
        # A block before the first line would take its text-indent away, so the line box itself is moved.
        return f".{name}{{margin:-{_short(over)}em 0 -{_short(under)}em}}"
    return f".{name}::before{{margin-bottom:-{_short(over)}em}}.{name}::after{{margin-top:-{_short(under)}em}}"


def night_css(night: Night) -> str:
    """The numbers and colours of one night. Everything else is in page.css."""
    word, phrase = night.word_line, night.phrase_lines[0]
    family, italic, _ = FONTS[word.font]
    unit, part = _unit(night)
    loud = sum(night.shape) / len(night.shape) if night.shape else 0.5
    values = {
        "ar": _short(night.photo_width / night.photo_height), "uw": _short(unit), "par": _short(part), "pf": _short(phrase.size),
        "air": _short(1 - loud), "wf": family, "ww": word.weight, "ws": "italic" if italic else "normal",
        "wt": _short(word.tracking) + "em", "wr": _short(word.size / phrase.size),
    }
    if night.layout == "entry":
        indent = (night.phrase_lines[1].x - word.x) / phrase.size if len(night.phrase_lines) > 1 else 1.1
        values |= {"ind": _short(indent), "hang": _short((phrase.x - word.x) / phrase.size - indent)}
    css = [":root{" + "".join(f"--{name}:{value};" for name, value in values.items()) + _theme(night.colours["light"]) + "}\n",
           "@media (prefers-color-scheme:dark){:root{" + _theme(night.colours["dark"]) + "}}\n"]
    if night.ink:
        word_ink, phrase_ink, stop_ink = night.ink
        # A centred phrase may stop shrinking at 15 px, because it grows evenly from its own middle.
        css += [_on_photograph("word", word, night.height, word.size * WORD_RATIO, None, word_ink),
                _on_photograph("phrase", phrase, night.height, phrase.line_height, 15 if phrase.align == "center" else None, phrase_ink),
                f'[data-layout="photo"] .stop{{color:{stop_ink}}}\n',
                # Until the photograph arrives the lettering stands on the ground that shows it best.
                f'[data-layout="photo"] figure img{{background:{max(WAITING_GROUNDS, key=lambda ground: contrast(ground, phrase_ink))}}}\n']
    if night.layout == "entry":
        css.append(f'[data-layout="entry"] .phrase{{line-height:{_short(phrase.line_height / phrase.size)}}}\n')
    phrase_ratio = phrase.line_height / phrase.size if night.layout in {"entry", "photo"} else PHRASE_RATIO
    css.append("@supports not (text-box:trim-both cap alphabetic){" + _trim("word", word, WORD_RATIO) + _trim("phrase", phrase, phrase_ratio, hanging=night.layout == "entry") + "}\n")
    return "".join(css)


# One night to HTML


def _clock(seconds: int) -> str:
    return f"{seconds // 60}′{seconds % 60:02d}″"


def _spoken(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    parts = [f"{minutes} minute{'' if minutes == 1 else 's'}"] if minutes else []
    return " ".join([*parts, f"{rest} second{'' if rest == 1 else 's'}"])


def _date_text(date: datetime.date) -> str:
    return f"{date.day} {MONTHS[date.month - 1]} {date.year}"


def _with_query(address: str, **values: object) -> str:
    parts = urlsplit(address)
    query = dict(parse_qsl(parts.query, keep_blank_values=True)) | {name: str(value) for name, value in values.items()}
    return urlunsplit(parts._replace(query=urlencode(query)))


def _credit_link(address: str) -> str:
    """Unsplash asks for these two values on every link that credits a photograph."""
    return escape(_with_query(address, utm_source="siyuan_zhu_profile", utm_medium="referral"))


def _photo_height(night: Night, width: int) -> int:
    return round(width * night.photo_height / night.photo_width)


def _figure(night: Night, dark_plate: bool) -> str:
    small, large = (escape(_with_query(night.photo_src, w=width, h=_photo_height(night, width), fit="crop", auto="format", q=80))
                    for width in PHOTO_WIDTHS)
    folder = f"/{night.date}/"
    dark = f'<source media="(prefers-color-scheme:dark)" srcset="{folder}plate-dark.webp">' if dark_plate else ""
    return (
        f'<figure><img src="{large}" srcset="{small} {PHOTO_WIDTHS[0]}w, {large} {PHOTO_WIDTHS[1]}w" '
        f'sizes="(max-width:760px) 100vw, {SHOWN_WIDTH[night.layout]}px" width="{PHOTO_WIDTHS[1]}" '
        f'height="{_photo_height(night, PHOTO_WIDTHS[1])}" alt="{escape(night.alt)}" fetchpriority="high"></figure>'
        # Shown only when the photograph does not come: the finished plate from our own files. The heading and the
        # phrase stay in the page for a listener, so the plate says nothing.
        f'<template class="still"><picture>{dark}<img src="{folder}plate.webp" alt="" width="{GRID}" height="{round(night.height)}"></picture></template>'
    )


def _phrase_html(night: Night) -> str:
    text = " <br>".join(escape(line.text) for line in night.phrase_lines)
    return text[:-1] + '<span class="stop">.</span>' if text.endswith(".") else text


def _mark_svg(bar: int) -> str:
    play = '<path class="play" d="M1.6 1.1 10.4 6 1.6 10.9Z" fill="none" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>'
    pause = ('<g class="pause" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><path d="M2.6 1.2v9.6M8.4 1.2v9.6"/></g>')
    if bar == 2:
        levels = ((".4", "6", "6"), ("4.55", "0", "12"), ("8.7", "3.7", "8.3"))
        pause = '<g class="pause" fill="currentColor">' + "".join(
            f'<rect class="lv" x="{x}" y="{y}" width="1.9" height="{height}" rx=".95"/>' for x, y, height in levels) + "</g>"
    return f'<svg viewBox="0 0 11 12" aria-hidden="true">{play}{pause}</svg>'


def _sound_html(night: Night, bar: int) -> str:
    title, maker = escape(str(night.piece["title"])), escape(str(night.piece["maker"]))
    italic = " data-italic" if night.phrase_lines[0].italic else ""
    shape = f' data-shape="{" ".join(str(round(value * 100)) for value in night.shape)}"' if night.shape else ""
    name, length = f"“{title}” {night.piece['credit']} {maker}", _clock(night.seconds)
    return (
        '<section class="sound" aria-label="Music for this edition">'
        f'<div class="bar" data-state="rest" data-seconds="{night.seconds}"{shape}>'
        f'<button class="mark" type="button" aria-label="Play {name}" data-name="{name}">{_mark_svg(bar)}</button>'
        f'<p class="title"{italic}>{title}</p>'
        '<div class="track" role="slider" tabindex="0" aria-label="Position in the piece" aria-valuemin="0" '
        f'aria-valuemax="{night.seconds}" aria-valuenow="0" aria-valuetext="0 seconds of {_spoken(night.seconds)}">'
        '<i class="line"></i><i class="dot"></i></div>'
        f'<span class="time" aria-hidden="true" data-full="{length}">{length}</span></div>'
        # The reader's own player: the bar drives it, and it shows itself when the script does not run.
        f'<audio class="plain" controls preload="none" aria-label="{name}" src="{escape(night.audio)}"></audio></section>'
    )


def _music_credit(raw: Mapping[str, object]) -> str:
    piece = {name: escape(str(value)) for name, value in raw.items()}
    maker = piece["maker"] if piece["credit"] == "by" else f'{piece["credit"]} {piece["maker"]}'
    return (f'<span class="ctitle"><a href="{piece["url"]}">{piece["title"]}</a> · </span><span class="nb">{maker}</span> · '
            f'<a class="nb" href="{piece["url"]}">{piece["source"]}</a> · <a class="nb" href="{piece["licence_url"]}">{piece["licence"]}</a>')


def _credits_html(night: Night) -> str:
    photographer, dated = escape(night.photographer), night.template in DATED
    music = f'<div><dt class="caps">Music</dt><dd>{_music_credit(night.piece)}</dd></div>' if night.piece else ""
    page = _credit_link(night.photo_page)
    photograph = (f'<a href="{page}" aria-label="Photograph by {photographer}, on Unsplash">on Unsplash</a>' if dated else
                  f'<a href="{_credit_link(night.profile)}">{photographer}</a> · <a href="{page}" aria-label="This photograph on Unsplash">Unsplash</a>')
    date = "" if dated else f'<time class="fdate caps" datetime="{night.date}">{_date_text(night.date)}</time>'
    return (f'<footer><div class="cred">{date}<dl id="credits">{music}'
            f'<div><dt class="caps">Photograph</dt><dd>{photograph}</dd></div></dl></div>'
            f'<a id="back" href="{EDITION}">Back to the edition</a></footer>')


def night_html(night: Night, files: Mapping[str, str], dark_plate: bool) -> str:
    """The whole page. files gives each asset's published path."""
    music = night.piece
    bar = (2 if BARS[night.template] == 3 and not night.shape else BARS[night.template]) if music else 0
    centred = night.layout in {"plate", "photo"} or (night.layout == "bleed" and night.centred)
    state = {"layout": night.layout, "template": night.template, "bar": bar, "state": "rest", "credits": "centre" if centred else "edges",
             "centred": int(night.centred), "slot": int(night.layout == "sleeve" and len(night.phrase_lines) == 2)}
    attributes = "".join(f' data-{name}="{value}"' for name, value in state.items())
    word, folder = escape(night.word), f"/{night.date}/"
    title = f'{escape(str(music["title"]))} · {word}' if music else f"{word} · {_date_text(night.date)}"
    upper, italic = " data-upper" if night.word_line.upper else "", " data-italic" if night.phrase_lines[0].italic else ""
    date = credit = ""
    if night.template in DATED:
        name = escape(night.photographer)
        date = f'<time class="pdate" datetime="{night.date}">{_date_text(night.date)}</time>'
        credit = f'<a class="pcredit" href="{_credit_link(night.profile)}" aria-label="Photograph by {name}">{name}</a>'
    sound, inside = _sound_html(night, bar) if music else "", night.layout in {"wall", "entry"}
    fonts = dict.fromkeys((FONTS[night.phrase_lines[0].font][2], FONTS[night.word_line.font][2], SMALL_FONT))
    preload = "".join(f'<link rel="preload" href="{files[name]}" as="font" type="font/woff2" crossorigin>\n' for name in fonts)
    theme = "".join(
        f'<meta name="theme-color" media="(prefers-color-scheme:{name})" content="{night.colours[name]["bg"]}" data-play="{night.colours[name]["bg_play"]}">\n'
        for name in ("light", "dark"))
    summary = escape(f"{night.word}. {night.phrase}" + (f" Music: {music['title']}, {music['credit']} {music['maker']}." if music else ""))
    scripts = "".join(f'<script src="{files[name]}" defer></script>\n' for name in (("picture.js", "bar.js") if music else ("picture.js",)))
    status = '<p class="sr" role="status"></p>\n' if music else ""
    return f"""<!doctype html>
<html lang="en"{attributes}>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<meta name="color-scheme" content="light dark">
{theme}<title>{title}</title>
<meta name="description" content="{summary}">
<link rel="canonical" href="{SITE}{folder}">
<link rel="icon" type="image/svg+xml" href="{files['icon.svg']}">
{preload}<link rel="stylesheet" href="{files['page.css']}">
<link rel="stylesheet" href="{folder}night.css">
{scripts}<main><div class="plate"><div class="plate-in"><h1 class="word"{upper}>{word}</h1>{date}{_figure(night, dark_plate)}<p class="phrase"{italic}>{_phrase_html(night)}</p>{sound if inside else ""}{credit}</div></div>{"" if inside else sound}</main>
{_credits_html(night)}
{status}</html>
"""


# The site folder


def _policy(nights: Iterable[Night]) -> str:
    recordings = " ".join(sorted({"https://" + urlsplit(night.audio).netloc for night in nights if night.audio})) or "'none'"
    return (f"default-src 'self'; img-src 'self' https://{PHOTO_HOST}; media-src {recordings}; object-src 'none'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _licences(nights: Iterable[Night]) -> str:
    rows = []
    for night in nights:
        if not (piece := night.piece):
            continue
        rows += [f"{night.date}  {piece['title']}", f"  {piece['credit']} {piece['maker']}, {piece['licence']} {piece['licence_url']}",
                 f"  {piece['source']}: {piece['url']}", ""]
    if rows:
        rows = ["Music on this site", "", *rows]
    return "\n".join([*rows, "Photographs: Unsplash, credited on each page.", "Typefaces: SIL Open Font License 1.1, texts in /fonts/.", ""])


def _publish_assets(out: Path, assets: Path) -> dict[str, str]:
    """Copy style, script and fonts under names that change with their content, so a browser may keep them."""
    files: dict[str, str] = {}
    (out / "a").mkdir()
    (out / "fonts").mkdir()

    def publish(name: str, data: bytes) -> None:
        stem, ending = name.rsplit(".", 1)
        files[name] = f"/a/{stem}.{hashlib.sha256(data).hexdigest()[:10]}.{ending}"
        (out / files[name][1:]).write_bytes(data)

    css = (assets / "page.css").read_text("utf-8")
    for name in sorted(set(re.findall(r"url\(fonts/([\w-]+\.woff2)\)", css))):
        publish(name, (assets / "fonts" / name).read_bytes())
        css = css.replace(f"url(fonts/{name})", f"url({files[name]})")
    publish("page.css", css.encode("utf-8"))
    for name in ("picture.js", "bar.js", "icon.svg"):
        publish(name, (assets / name).read_bytes())
    for path in sorted((assets / "fonts").glob("OFL-*.txt")):
        shutil.copyfile(path, out / "fonts" / path.name)
    return files


def _write_site(ordered: Sequence[Night], plates: Path, out: Path, assets: Path) -> None:
    files = _publish_assets(out, assets)
    for night in ordered:
        folder, dark = out / str(night.date), plates / f"{night.date}-dark.webp"
        folder.mkdir()
        shutil.copyfile(plates / f"{night.date}.webp", folder / "plate.webp")
        if dark.is_file():
            shutil.copyfile(dark, folder / "plate-dark.webp")
        (folder / "night.css").write_text(night_css(night), "utf-8")
        html = night_html(night, files, dark.is_file())
        (folder / "index.html").write_text(html, "utf-8")
        if night is ordered[0]:
            (out / "index.html").write_text(html, "utf-8")
    (out / "404.html").write_text((assets / "404.html").read_text("utf-8").replace("{page.css}", files["page.css"]), "utf-8")
    (out / ".htaccess").write_text((assets / "htaccess").read_text("utf-8").replace("{policy}", _policy(ordered)), "utf-8")
    (out / "LICENCES.txt").write_text(_licences(ordered), "utf-8")


def build_site(records: Iterable[object], plates: Path, out: Path, assets: Path = ASSETS) -> SiteReport:
    """Write the whole site into the empty folder out. plates holds DATE.webp and DATE-dark.webp, each as its record names it."""
    out = out.resolve()
    if out.exists() and any(out.iterdir()):
        raise ValueError("the output folder is not empty")
    report, nights = SiteReport(), {}
    for record in records:
        try:
            night = check_record(record)
            if night.date in nights:
                raise ValueError("a second record for this date")
            for name, ending in (("light", ""), ("dark", "-dark")):
                path = plates / f"{night.date}{ending}.webp"
                if not path.is_file():
                    raise ValueError("the finished plate is missing")
                # A crash between two renames of the join leaves one new plate beside an old one.
                if hashlib.sha256(path.read_bytes()).hexdigest() != record["plates"][name]:
                    raise ValueError("the finished plate is not the one that the record names")
            nights[night.date] = night
        except (ValueError, OSError) as error:
            date = record.get("date") if isinstance(record, dict) else None
            reason = "the finished plate cannot be read" if isinstance(error, OSError) else str(error)
            report.left_out.append((date[:10] if isinstance(date, str) else "?", reason))
    if not nights:
        raise ValueError("no edition can be shown")
    ordered = [nights[date] for date in sorted(nights, reverse=True)]
    # Built beside its place and then renamed, so that an error never leaves half a site.
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        _write_site(ordered, plates, work, assets)
        work.chmod(0o755)
        work.replace(out)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    report.nights = [str(night.date) for night in ordered]
    return report


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, required=True, help="folder with one JSON record for each edition")
    parser.add_argument("--plates", type=Path, required=True, help="folder with the finished plates")
    parser.add_argument("--out", type=Path, required=True, help="empty folder for the site")
    options = parser.parse_args(arguments)
    records = []
    for path in sorted(options.records.glob("*.json")):
        try:
            records.append(json.loads(path.read_text("utf-8")))
        except (OSError, ValueError, RecursionError):
            print(f"left out {path.name}: not JSON", file=sys.stderr)
    report = build_site(records, options.plates, options.out)
    print(f"pages: {len(report.nights)}")
    for date, reason in report.left_out:
        print(f"left out {date}: {reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
