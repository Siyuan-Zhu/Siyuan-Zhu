"""Builds the nights that check.mjs measures: one night with music for each template, and two nights without. python -m tests.test_phone_browser.make_site FOLDER"""
from __future__ import annotations

import datetime
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image

from src.sound.listen_page import build_site
from tests import listen_records

FIRST = datetime.date(2030, 3, 1)
# The two nights without music: (template, date).
QUIET = (("S1_PLATE", "2030-03-09"), ("S1_FRAME", "2030-03-10"))


def nights() -> list[tuple[str, str, bool]]:
    """(date, template, music) in the order that the page's tests read them."""
    music = [((FIRST + datetime.timedelta(days=step)).isoformat(), template, True) for step, template in enumerate(listen_records.TEMPLATES)]
    return music + [(date, template, False) for template, date in QUIET]


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    picture = Image.new("RGB", (600, 400), (90, 70, 60))
    picture.save(folder / "photo.jpg")
    records = []
    for date, template, _ in nights():
        record = listen_records.night(template, date)
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{date}{ending}.webp"
            picture.save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        records.append(record)
    report = build_site(records, plates, folder / "site", without_music=[date for _, date in QUIET])
    assert not report.left_out, report.left_out
    (folder / "nights.json").write_text(json.dumps([{"date": date, "template": template, "music": music} for date, template, music in nights()]))
