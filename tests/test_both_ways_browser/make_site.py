"""Builds the photograph pages that the other test sites do not: one night for each template (so bars 1, 2 and 3), the three spaces (whole,
edge and window) and one night without music. check.mjs plays them forward and back. python -m tests.test_both_ways_browser.make_site FOLDER"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from PIL import Image

from src.sound.listen_page import build_site
from src.sound.space import SPACES, PhotoFacts
from tests import listen_records

NIGHTS = {f"2030-05-0{i + 1}": template for i, template in enumerate(listen_records.TEMPLATES)}
QUIET = "2030-05-09"

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    records, spaces = [], {}
    for i, (day, template) in enumerate([*NIGHTS.items(), (QUIET, "S1_PLATE")]):
        record = listen_records.night(template, day)
        if day == QUIET:
            record |= {"piece": None, "recording": None}
        else:
            record["recording"]["seconds"] = 60
        picture = Image.new("RGB", (600, 400), (90 + 10 * i, 70, 60))
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{day}{ending}.webp"
            picture.save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        picture.save(folder / f"{day}.jpg")
        records.append(record)
        spaces[day] = SPACES[i % len(SPACES)]
    report = build_site(records, plates, folder / "site", spaces=spaces, facts={day: PhotoFacts() for day in spaces})
    assert not report.left_out, report.left_out
    (folder / "nights.json").write_text(json.dumps(NIGHTS | {QUIET: "S1_PLATE"}))
