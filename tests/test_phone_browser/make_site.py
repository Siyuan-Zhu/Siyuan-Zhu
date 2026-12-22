"""Builds the nights that check.mjs measures: nights with music for each template (one for each way of the credits; with bar 1, one for each pair of ways), two nights without, and nights in the light of their photograph. python -m tests.test_phone_browser.make_site FOLDER"""
from __future__ import annotations

import datetime
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image

from src.sound.cast import cast
from src.sound.listen_page import BARS, build_site, turns
from tests import listen_records

FIRST = datetime.date(2030, 3, 1)
# One night for each way of the credits whose recording does not come (the server answers 404): (template, way).
GONE = (("S1_ENTRY", "label"), ("S1_FRAME", "entry"))
# The two nights without music: (template, date).
QUIET = (("S1_PLATE", "2030-07-01"), ("S1_FRAME", "2030-07-02"))
# Nights in the light of their photograph, one for each bar and one whose plate has its words on the photograph: (template, date).
LIT = (("S1_PLATE", "2030-09-01"), ("S1_SLEEVE", "2030-09-02"), ("S1_FRAME", "2030-09-03"), ("S1_CAESURA", "2030-09-04"))


def nights() -> list[tuple[str, str, bool]]:
    """(date, template, music) in the order that the page's tests read them."""
    music, day = [], FIRST
    for template in listen_records.TEMPLATES:
        pairs = (("label", "frame"), ("entry", "track"), ("label", "track"), ("entry", "frame")) if BARS[template] == 1 else (("label", "frame"), ("entry", "track"))
        for wanted in pairs:
            while turns(day) != wanted:
                day += datetime.timedelta(days=1)
            music.append((day.isoformat(), template, True))
            day += datetime.timedelta(days=1)
    return music + [(date, template, False) for template, date in QUIET]


def gone() -> list[tuple[str, str]]:
    """(date, template) of the nights whose recording does not come, after every other night."""
    found, day = [], datetime.date(2030, 8, 1)
    for template, way in GONE:
        while turns(day)[0] != way:
            day += datetime.timedelta(days=1)
        found.append((day.isoformat(), template))
        day += datetime.timedelta(days=1)
    return found


def expected(date: str, template: str, music: bool) -> dict:
    """The way of the credits and, on a night with bar 1, the way of the bar, as the page must name them."""
    credits, line = turns(datetime.date.fromisoformat(date))
    return {"phone": credits, "line": line if music and BARS[template] == 1 else None}


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    picture = Image.new("RGB", (600, 400), (90, 70, 60))
    picture.save(folder / "photo.jpg")
    records, casts = [], {}
    for date, template in [(date, template) for date, template, _ in nights()] + gone() + [(date, template) for template, date in LIT]:
        record = listen_records.night(template, date)
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{date}{ending}.webp"
            picture.save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        records.append(record)
        if (template, date) in LIT:
            casts[date] = cast((folder / "photo.jpg").read_bytes(), record["colours"]["dark"])
    report = build_site(records, plates, folder / "site", without_music=[date for _, date in QUIET], spaces={date: "light" for date in casts}, casts=casts)
    assert not report.left_out, report.left_out
    (folder / "nights.json").write_text(json.dumps([{"date": date, "template": template, "music": music, **expected(date, template, music)} for date, template, music in nights()]
                                                 + [{"date": date, "template": template, "music": True, "gone": True, **expected(date, template, True)} for date, template in gone()]
                                                 + [{"date": date, "template": template, "music": True, "light": True, **expected(date, template, True)} for template, date in LIT]))
