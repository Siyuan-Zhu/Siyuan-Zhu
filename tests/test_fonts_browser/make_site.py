"""Builds the nights whose word and phrase check.mjs draws with the cut fonts and with the whole ones: one night for each face of the word,
a night whose words go beyond ASCII, one with characters outside the fixed set, and every night kept in data/listen. python -m tests.test_fonts_browser.make_site FOLDER"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

from src.sound.listen_page import build_site
from tests import listen_records
from tests.test_listen_fonts import BEYOND, _accented, _beyond, _kept_nights, _plates

# caslon, instr italic, gloock, Corm in capitals, Marcellus
TEMPLATES = ("S1_PLATE", "S1_SLEEVE", "S1_BLEED", "S1_SUBTITLE", "S1_WALL")

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    records = [listen_records.night(template, f"2030-04-0{day}") for day, template in enumerate(TEMPLATES, start=1)] + [_accented(), _beyond()]
    plates = folder / "plates"
    _plates(plates, records)
    for path in _kept_nights():
        records.append(json.loads(path.read_text("utf-8")))
        for ending in ("", "-dark"):
            (plates / f"{path.stem}{ending}.webp").write_bytes(path.with_name(f"{path.stem}{ending}.webp").read_bytes())
    Image.new("RGB", (600, 400), (90, 70, 60)).save(folder / "photo.jpg")
    report = build_site(records, plates, folder / "site")
    assert not report.left_out, report.left_out
    # BEYOND has characters outside the fixed set: its page loads a whole font as well.
    (folder / "nights.json").write_text(json.dumps({"nights": report.nights, "beyond": [BEYOND]}))
