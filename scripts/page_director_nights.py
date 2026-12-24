#!/usr/bin/env python3
"""Past nights as page_director_test.py needs them, made from what this repository has published: OUT/DAY/ with record.json, both plates and photo.jpg.

    page_director_nights.py OUT --before 2026-12-23 [--nights 24]        from the top of a checkout with its whole history

A listening record says where the edition drew each line. For past nights nobody kept that, so every setting of the edition is drawn again beside the night's
own photograph (assets/pulse) and compared with the published plate; the closest one gives the record. The piece is a stand-in, the same for every night, so
that each page has its bar. A night that no setting comes close to is left out and named. Nothing is fetched and nothing is paid."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import datetime as dt
import hashlib
import io
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Iterator, Sequence

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.zeitgeist.plate import edition_look as look
from src.zeitgeist.plate.edition_lines import measure_with_colour
from src.zeitgeist.plate.page_colours import page_colours
from tests.listen_records import night as sample

MANIFEST = "assets/pulse_manifest.json"
FAR = 3.0          # per cent of the plate's points that may differ clearly
WIDE = 1200


def git(*words: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *words], capture_output=True, check=True).stdout


def published(before: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """For each night before this day, the newest commit that published it, with its manifest."""
    found: dict[str, tuple[str, dict[str, Any]]] = {}
    for commit in git("log", "--format=%H", "HEAD", "--", MANIFEST).decode().split():
        manifest = json.loads(git("show", f"{commit}:{MANIFEST}"))
        if manifest["date"] < before and manifest["archetype"] in look.TEMPLATES:
            found.setdefault(manifest["date"], (commit, manifest))
    return found


def plans(manifest: dict[str, Any], photograph: Image.Image, credit: str) -> Iterator[Any]:
    """Every setting in which the edition may have drawn this night."""
    template, day, word, gloss = manifest["archetype"], manifest["date"], manifest["word"], manifest["gloss"]
    number = dt.date.fromisoformat(day).toordinal()
    letterings = dict.fromkeys([f"v2+{look.font_set_for(template, day)}", "v2+caslon", "v2+roman", "v2+instrument", "v2+didone", "v2", "v1"])
    for lettering, voice, centred, setting in product(letterings, look.VOICES, (False, True) if template == "S1_BLEED" else (False,), ("standard", "large")):
        for face in dict.fromkeys([*look.PAIRS_V2[voice], *look.PAIRS[voice]]):
            try:
                with look.use_lettering(lettering):
                    placed = look.place_on_photo(photograph, template, voice, face, word, gloss, day, credit) if template in look.ON_PHOTO else None
            except Exception:   # a setting that this night can not have
                continue
            if template not in look.ON_PHOTO or placed is not None:
                yield look.NightPlan(template, voice, face, number % 2 == 0, look.device_for(template, number % 2 == 0, number), centred, placed, setting, lettering)


def _grey(image: Image.Image, height: int) -> np.ndarray:
    return np.asarray(image.resize((WIDE, height)).convert("L"), int)


def rebuilt(job: tuple[str, str, dict[str, Any], dict[str, Any], Path]) -> str:
    """Makes one night's folder; the line to print."""
    day, commit, manifest, entry, out = job
    word, gloss, credit = manifest["word"], manifest["gloss"], entry.get("unsplash_photographer") or ""
    plates = {name: git("show", f"{commit}:assets/daily_pulse_{name}.webp") for name in ("light", "dark")}
    plate = Image.open(io.BytesIO(plates["light"])).convert("RGB")
    photograph = Image.open(io.BytesIO(git("show", f"HEAD:assets/pulse/{day}.webp"))).convert("RGB")
    best, seen = (FAR, None), _grey(plate, plate.height // 2)
    for plan in plans(manifest, photograph, credit):
        try:
            again = look.render_edition_pair(photograph, word=word, gloss=gloss, date_iso=day, credit=credit, plan=plan)[0].convert("RGB")
        except Exception:
            continue
        if abs(again.height - plate.height) <= 60 and (far := float((np.abs(_grey(again, plate.height // 2) - seen) > 40).mean() * 100)) < best[0]:
            best = far, plan
    far, plan = best
    if plan is None:
        return f"{day}: left out, no setting gives its plate"
    try:
        lines, colour = measure_with_colour(plan, photograph, word, gloss, day, credit)
    except Exception as fault:
        return f"{day}: left out, not measured ({type(fault).__name__})"
    stand_in = sample(manifest["archetype"], day)
    record = {"schema_version": 1, "date": day, "word": word, "phrase": gloss, **lines, "colours": page_colours(photograph, colour),
              "photo": {**stand_in["photo"], "name": credit, "profile": entry.get("unsplash_profile_url"), "page": manifest["media_provenance"]["source_url"]},
              "piece": {**stand_in["piece"], "word": word, "title": "A Sample Piece"}, "recording": stand_in["recording"], "publication_id": manifest["publication_id"],
              "plates": {name: hashlib.sha256(data).hexdigest() for name, data in plates.items()}}
    folder = out / day
    folder.mkdir(parents=True)
    photograph.save(folder / "photo.jpg", quality=92)
    (folder / f"{day}.webp").write_bytes(plates["light"])
    (folder / f"{day}-dark.webp").write_bytes(plates["dark"])
    (folder / "record.json").write_text(json.dumps(record, indent=1), "utf-8")
    return f"{day}: made, {far:.2f} per cent apart"


def main(words: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("--before", required=True)
    parser.add_argument("--nights", type=int, default=24)
    given = parser.parse_args(words)
    entries = {entry["date"]: entry for entry in json.loads(git("show", "HEAD:data/pulse_feed.json"))["entries"]}
    found = published(given.before)
    days, made = sorted(found, reverse=True), 0
    given.out.mkdir(parents=True)
    with ProcessPoolExecutor() as hands:
        while days and made < given.nights:   # an older night takes the place of one that was left out
            some, days = days[:given.nights - made], days[given.nights - made:]
            for line in hands.map(rebuilt, [(day, *found[day], entries[day], given.out) for day in some]):
                print(line, flush=True)
            made = len(list(given.out.iterdir()))
    print(f"{made} of {given.nights} nights")
    return 0 if made == given.nights else 1


if __name__ == "__main__":
    sys.exit(main())
