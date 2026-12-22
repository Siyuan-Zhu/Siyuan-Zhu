"""Builds a site of generated nights for check.mjs: one for each layout, one whose lettering stands in a picture full of strokes, so that
the place made for it can be seen, each of these once more as a night without music, and each layout once more with the longest word and the longest
credits. python -m tests.test_drawn_browser.make_site FOLDER [--template-bar]"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from src.sound.drawn import Lettering, draw_night, drawn_files
from src.sound.edition import FONTS, read_night
from src.sound.engrave import seal
from src.sound.listen_page import build_site, lettering_of, read_drawn
from tests import listen_records
from tests.test_drawn import PAPER, SCREEN, SKY, crowded
from tests.test_engrave import encoded

NIGHTS = {"2030-02-03": ("free", "S1_FRAME", SCREEN), "2030-02-04": ("sky", "S1_PLATE", SKY),
          "2030-02-05": ("inside", "S1_SLEEVE", PAPER), "2030-02-06": ("under", "S1_ENTRY", crowded())}
FULL, LETTERING, STROKES = "2030-02-07", "2030-02-05", "2030-02-06"
SILENT = {f"2030-03-0{day[-1]}": day for day in [*NIGHTS, FULL]}
# A long word in spaced capitals, as wide as each layout lets it be, with where it begins; the last is "left free" with the word at one side and a long sentence.
LONG = {"2030-04-03": ("2030-02-03", 1190, 80), "2030-04-04": ("2030-02-04", 580, 385), "2030-04-05": ("2030-02-05", 540, 720), "2030-04-06": ("2030-02-06", 638, 0),
        "2030-04-07": ("2030-02-03", 1000, 80)}


def lengthen(record: dict, day: str) -> None:
    """The longest word, in the widest lettering, and the longest title and names that a record may hold."""
    record["word"] = record["piece"]["word"] = word = "Counterrevolutionary"
    record["lines"]["word"] |= {"text": word, "upper": True, "tracking": .2, "weight": 400}
    record["lines"]["word"]["font"] = max(FONTS, key=lambda font: Lettering(word.upper(), "", font, 400, .2, "corm", True).places(1)[1])
    record["piece"]["title"] = ("The Long Road Home Through the Winter Fields " * 3)[:120].strip()
    record["photo"]["name"] = record["piece"]["maker"] = ("Wilhelmina Featherstonehaugh " * 5)[:120].strip()
    record["piece"] |= {"credit": "played by", "licence": "Public Domain Mark 1.0", "licence_url": "https://creativecommons.org/publicdomain/mark/1.0/"}
    if day == [*LONG][-1]:
        record["phrase"] = ("A light kept for whoever comes late. " * 6)[:200].strip()
        record["lines"]["phrase"] = [record["lines"]["phrase"][0] | {"text": record["phrase"]}]


def copy(folder: Path, night: str, strokes: str, layout_of: str, **changes: object) -> None:
    """The drawing of one night made from the strokes of a night and the layout of a night."""
    data, ink, layout = (Path(path) for path in drawn_files(night, folder))
    lines, colours, _ = (Path(path).read_bytes() for path in drawn_files(strokes, folder))
    sealed = seal(lines[40:], colours, night)
    data.write_bytes(sealed)
    ink.write_bytes(colours)
    layout.write_text(json.dumps(json.loads(Path(drawn_files(layout_of, folder)[2]).read_text()) | changes | {"sha256": hashlib.sha256(sealed).hexdigest()}))


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates, drawings, records = folder / "plates", folder / "drawings", []
    for each in (plates, drawings):
        each.mkdir(parents=True, exist_ok=True)
    kinds = NIGHTS | {FULL: NIGHTS[LETTERING]}
    kinds |= {silent: kinds[day] for silent, day in SILENT.items()} | {long: kinds[day] for long, (day, _, _) in LONG.items()}
    kinds["2030-04-07"] = ("free", "S1_SLEEVE", SCREEN)
    for day, (_, template, picture) in kinds.items():
        record = listen_records.night(template, day) | ({"piece": None, "recording": None} if day in SILENT else {})
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{day}{ending}.webp"
            picture.resize((600, 400)).save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        record["colours"]["light"]["word"], record["colours"]["dark"]["word"] = "#8a4b12", "#e0a84a"
        if day in LONG:
            lengthen(record, day)
        records.append(record)
        (folder / f"{day}.jpg").write_bytes(encoded(picture))
        if day in NIGHTS:
            print(day, template, draw_night(encoded(picture), read_night(record), drawings).kind)
    copy(drawings, FULL, STROKES, LETTERING, ground="night")
    for silent, day in SILENT.items():
        copy(drawings, silent, day, day)
    nights = {record["date"]: read_night(record) for record in records}
    for long, (day, width, x) in LONG.items():
        lettering = Lettering.of(nights[long])
        size = width / lettering.places(1)[1]
        place = {"x": x, "size": size, "width": width, "cap": lettering.places(size)[2], "left": x, "block": width} if x else {"size": size, "width": width}
        copy(drawings, long, day, day, lettering=lettering_of(nights[long]), **place)
    report = build_site(records, plates, folder / "site", templates={day: read_drawn(day, drawings) for day in kinds},
                        template_bar="--template-bar" in sys.argv)
    assert not report.left_out and report.pictures[FULL]["reason"] is None
    assert all(report.pictures[day]["reason"] is None for day in LONG), report.pictures
    (folder / "long.json").write_text(json.dumps({long: NIGHTS[day][0] for long, (day, _, _) in LONG.items()}))
    (folder / "silent.json").write_text(json.dumps(SILENT))
    (folder / "nights.json").write_text(json.dumps({day: kind for day, (kind, _, _) in NIGHTS.items()}))
