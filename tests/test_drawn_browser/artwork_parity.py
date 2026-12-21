"""The media controls' picture (src/sound/artwork.py) against the page's own painter (assets/engraving.js) in headless Chrome: one drawing, on the
light and on the night ground, painted whole at the sheet's size by both, then the square that crop_of chooses brought down to 64 px.
The mean difference must stay under LIMIT levels of 255.
  python -m tests.test_drawn_browser.make_site FOLDER
  python -m tests.test_drawn_browser.artwork_parity make FOLDER
  node tests/test_drawn_browser/artwork_parity.mjs FOLDER
  python -m tests.test_drawn_browser.artwork_parity compare FOLDER
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from src.sound import artwork
from src.sound.listen_page import drawn_files

NIGHT = "2030-02-06"  # make_site's night drawn under the word
LIMIT = 4.0
CASES = {"light": ("#fbf0ea", "#211d1b", False), "night": ("#100d0b", "#eef2f6", True)}


def painter(folder: Path, name: str) -> artwork.Painter:
    ground, ink, night = CASES[name]
    return artwork.Painter(drawn_files(NIGHT, folder / "drawings")[0].read_bytes(), ground, ink, night=night)


def make(folder: Path) -> None:
    out = folder / "parity"
    out.mkdir(exist_ok=True)
    data, ink, _ = drawn_files(NIGHT, folder / "drawings")
    cases = []
    for name, (ground, colour, night) in CASES.items():
        sheet = painter(folder, name).ink_state(1, 0, 0, artwork.W, artwork.H, ss=4)
        Image.fromarray(np.clip(sheet, 0, 255).round().astype(np.uint8)).save(out / f"{name}-py.png")
        cases.append({"name": name, "ground": ground, "ink": colour, "night": night, "day": NIGHT,
                      "file": "/" + data.relative_to(folder).as_posix(), "colours": "/" + ink.relative_to(folder).as_posix()})
    (out / "cases.json").write_text(json.dumps(cases))


def compare(folder: Path) -> int:
    out, failed = folder / "parity", 0
    for name in CASES:
        x0, y0, side = artwork.crop_of(painter(folder, name), None, None)
        shown = {}
        for who in ("py", "js"):
            with Image.open(out / f"{name}-{who}.png") as image:
                whole = image.convert("RGB")
            shown[who] = (np.asarray(whole, float), np.asarray(whole.crop((x0, y0, x0 + side, y0 + side)).resize((64, 64), Image.LANCZOS), float))
        sheet, small = (float(np.abs(shown["py"][i] - shown["js"][i]).mean()) for i in (0, 1))
        ok = small < LIMIT
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name} ground: square ({x0}, {y0}, {side}) at 64 px differs by {small:.2f} of 255 (limit {LIMIT}); the whole sheet at 1350 px by {sheet:.2f}")
    return 1 if failed else 0


if __name__ == "__main__":
    what, where = sys.argv[1], Path(sys.argv[2])
    sys.exit(make(where) if what == "make" else compare(where))
