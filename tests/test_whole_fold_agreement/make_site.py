"""Builds the site that measure.mjs opens: past nights on the whole-photograph page, with short and long sentences and tall, wide and square photographs.
python -m tests.test_whole_fold_agreement.make_site FOLDER

The real nights are the public records in data/listen. The invented ones are made from tests/listen_records with made-up words and sentences.
FOLDER/records.json holds every record, so that compare.py asks fold.py about the very same nights."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from src.sound.fold import WINDOWS
from src.sound.listen_page import build_site
from tests import listen_records

REPO = Path(__file__).resolve().parents[2]
# In units of the edition's 1200 grid, as a record holds them.
SHAPES = {"tall": (600, 900), "narrow": (540, 960), "wide": (1200, 675), "square": (800, 800), "panorama": (1200, 450)}
SENTENCES = {
    "short": ("Lantern", "Snow on the step."),
    "long": ("Candlelight", "A lamp left burning in the upper window for the ones who walk home late across the fields."),
}
# The longest a record holds, a word of two parts and a long title on the bar: the phone's first screen too is passed.
STRESS = ("Lantern light", "The last lamp on the hill road stays lit past midnight, and the snow on the step keeps every footprint of the ones who"
          " came home late, slow and quiet, across the white fields.", "Nocturne for a Kitchen Window in the Long Snow of the Year")
STRESSED = (("S1_SLEEVE", "narrow"), ("S1_ENTRY", "square"), ("S1_WALL", "tall"), ("S1_BLEED", "narrow"), ("S1_PLATE", "panorama"), ("S1_FRAME", "tall"))


def picture(width: int, height: int) -> bytes:
    """A photograph of the given shape: a soft gradient with a frame."""
    image = Image.new("RGB", (width, height), "#6d7a80")
    draw = ImageDraw.Draw(image)
    for row in range(0, height, 8):
        tone = 70 + row * 90 // height
        draw.rectangle((0, row, width, row + 8), fill=(tone, tone + 10, tone + 20))
    draw.rectangle((0, 0, width - 1, height - 1), outline="#f2c14e", width=8)
    data = io.BytesIO()
    image.save(data, "JPEG", quality=60)
    return data.getvalue()


def worded(record: dict, word: str, sentence: str) -> dict:
    """The record with another word and sentence, in as many lines as its template sets."""
    lines = record["lines"]
    lines["word"]["text"], record["word"] = word, word
    if len(lines["phrase"]) == 1:
        lines["phrase"][0]["text"] = sentence
    else:
        words = sentence.split()
        lines["phrase"] = lines["phrase"][:2]
        lines["phrase"][0]["text"], lines["phrase"][1]["text"] = " ".join(words[:len(words) // 2]), " ".join(words[len(words) // 2:])
    record["phrase"] = sentence
    if record.get("piece"):
        record["piece"]["word"] = word
    return record


def invented(plates: Path, folder: Path) -> list[dict]:
    plan = [(template, shape, length, word, sentence, None) for template in listen_records.TEMPLATES for shape in SHAPES
            for length, (word, sentence) in SENTENCES.items()]
    plan += [(template, shape, "stress", *STRESS) for template, shape in STRESSED]
    records = []
    for day, (template, shape, length, word, sentence, title) in enumerate(plan, 1):
        date = f"2030-{1 + (day - 1) // 28:02d}-{1 + (day - 1) % 28:02d}"
        width, height = SHAPES[shape]
        record = worded(listen_records.night(template, date), word, sentence) | {"photo_width": width, "photo_height": height}
        if template == "S1_BLEED" and shape in ("tall", "square", "narrow"):
            # The band: the word at the left and the sentence at the right.
            for line in record["lines"]["phrase"]:
                line |= {"align": "right", "x": 1142}
        if title:
            record["piece"]["title"] = title
        elif day % 2:
            record |= {"piece": None, "recording": None}
        for theme, ending in (("light", ""), ("dark", "-dark")):
            (plates / f"{date}{ending}.webp").write_bytes(picture(300, 200))
            record["plates"][theme] = hashlib.sha256((plates / f"{date}{ending}.webp").read_bytes()).hexdigest()
        (folder / f"{date}.jpg").write_bytes(picture(width, height))
        records.append(record | {"label": f"{template} {shape} {length}"})
    return records


def real(plates: Path, folder: Path) -> list[dict]:
    records = []
    for path in sorted((REPO / "data/listen").glob("*.json")):
        record = json.loads(path.read_text("utf-8"))
        for ending in ("", "-dark"):
            shutil.copyfile(path.with_name(f"{path.stem}{ending}.webp"), plates / f"{path.stem}{ending}.webp")
        (folder / f"{path.stem}.jpg").write_bytes(picture(record["photo_width"], record["photo_height"]))
        records.append(record | {"label": f"{record['template']} real {path.stem}"})
    return records


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    records = real(plates, folder) + invented(plates, folder)
    report = build_site([{k: v for k, v in record.items() if k != "label"} for record in records], plates, folder / "site")
    assert not report.left_out, report.left_out
    (folder / "records.json").write_text(json.dumps(records))
    (folder / "windows.json").write_text(json.dumps(WINDOWS))
