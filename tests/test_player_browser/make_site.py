"""Builds the one night that check.mjs plays: a photograph page with music. python -m tests.test_player_browser.make_site FOLDER"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from PIL import Image

from src.sound.listen_page import build_site
from tests import listen_records

NIGHT = "2030-02-03"

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    record = listen_records.night("S1_PLATE", NIGHT)
    record["recording"]["seconds"] = 120
    picture = Image.new("RGB", (600, 400), (90, 70, 60))
    for theme, ending in (("light", ""), ("dark", "-dark")):
        plate = plates / f"{NIGHT}{ending}.webp"
        picture.save(plate)
        record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
    picture.save(folder / f"{NIGHT}.jpg")
    report = build_site([record], plates, folder / "site")
    assert not report.left_out, report.left_out
