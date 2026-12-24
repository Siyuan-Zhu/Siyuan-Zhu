"""Every page that a night allows, built as the night itself builds it, measured in a browser, and pictured for the art director.

    CHROME=... python -m src.site_publish.director_pages RECORD.json PLATES PHOTOGRAPH.jpg OUT [--marks MARKS.json] [--every]

RECORD.json is the night's private record, PLATES the folder with its two plates, MARKS.json what somebody saw in the photograph (as in
data/page_choice; with a dress in it only the scenes are built). OUT gets pages.json (every page with its composition and what is wrong with it)
and one picture of each page that passed. What this prints is for a private place, not for a public log.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from typing import Any, Mapping, Sequence

from PIL import Image

from src.site_publish.director import Page
from src.site_publish.measure import faults
from src.sound.compose import Candidate, Composed, candidates, fell_back, marks_of, take
from src.sound.edition import Night
from src.sound.listen_page import accepted_nights, build_site
from src.sound.scene import SCENES
from src.sound.space import UNSEEN, composition

# The pages that may be offered. The others are built and wait for a yes: aside, facing, across. "space: light" isn't offered: on a dark photograph its
# light on the ground can look like dirt, and no measurement tells those nights from the others.
OFFERED = ("space: whole", "space: edge", "space: window", "space: corner", "space: spine", "drawn: in the sky", "drawn: left free", "drawn: inside", "drawn: under")
AT_ONCE = 4                      # browsers
MOST_BYTES = 400_000             # tools/launch/make_first.py refuses a heavier page, photograph and music not counted
TALL, GAP, AROUND, QUALITY = 750, 24, (128, 128, 128), 80
WINDOWS = {"wide": (1440, 900), "phone": (390, 844)}


def picture(seen: Path) -> bytes:
    """The first screen of the page on a computer and beside it on a phone, and under them, smaller, the same two while the piece is loud, as one JPEG."""
    rows = []
    for kind, tall in (("shown", TALL), ("loud", TALL // 2)):
        row = []
        for name, (width, height) in WINDOWS.items():
            if not (path := seen / f"{name}-{kind}.png").exists():   # a night without a piece
                break
            with Image.open(path) as whole:
                row.append(whole.convert("RGB").crop((0, 0, width, height)).resize((round(width * tall / height), tall), Image.Resampling.LANCZOS))
        else:
            rows.append(row)
    sheet = Image.new("RGB", (sum(shot.width for shot in rows[0]) + GAP, sum(row[0].height + GAP for row in rows) - GAP), AROUND)
    top = 0
    for row in rows:
        left = 0
        for shot in row:
            sheet.paste(shot, (left, top))
            left += shot.width + GAP
        top += row[0].height + GAP
    return jpeg(sheet)


def card(plate: Path) -> bytes:
    """The edition as the README shows it, as a JPEG."""
    with Image.open(plate) as opened:
        small = opened.convert("RGB")
        small.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    return jpeg(small)


def jpeg(image: Image.Image) -> bytes:
    data = io.BytesIO()
    image.save(data, "JPEG", quality=QUALITY)
    return data.getvalue()


def _built(record: Mapping[str, Any], night: Night, plates: Path, photograph: Path, marks: Path, each: Candidate, work: Path) -> tuple[Composed, str | None]:
    """The page in work/site, and why it can not go up as it is, if so."""
    data, composed = photograph.read_bytes(), Composed()
    date = str(night.date)
    take(composed, date, night, each, data, *marks_of(marks, date, data))
    report = build_site([record], plates, work / "site", templates=composed.drawings, spaces=composed.spaces, facts=composed.facts, casts=composed.casts, dresses=composed.dresses)
    if report.left_out:
        return composed, f"left out: {report.left_out[0][1]}"
    if fell_back(each.name, report.pictures[date]):
        return composed, "it fell back to the whole photograph"
    if (weight := report.pictures[date]["disk_bytes"]) > MOST_BYTES:
        return composed, f"it weighs {weight / 1000:.0f} kB, the most is {MOST_BYTES / 1000:.0f} kB"
    return composed, None


def look(work: Path, date: str, photograph: Path, seconds: float, only: str | None = None) -> dict[str, Any]:
    """What measure.mjs sees of the page in work/site, with its pictures in work/seen: in both looks, or in only one of measure.LOOKS. Raises ValueError when it sees nothing."""
    tools = {name: os.environ[name] for name in ("PATH", "HOME", "TMPDIR", "CHROME") if name in os.environ}   # a browser gets no key and no token
    words = ["node", str(Path(__file__).with_name("measure.mjs")), str(work / "site"), date, str(photograph), str(work / "seen"), *([only] if only else [])]
    with subprocess.Popen(words, env=tools, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True) as running:
        try:
            _, said = running.communicate(timeout=seconds)
        except BaseException:
            os.killpg(running.pid, signal.SIGKILL)   # node's browser goes with it
            raise
    if running.returncode:
        raise ValueError(f"it could not be measured: {said.strip()[-200:]}")
    return json.loads((work / "seen/measured.json").read_text("utf-8"))["sizes"]


def _one(record: Mapping[str, Any], night: Night, plates: Path, photograph: Path, marks: Path, each: Candidate, work: Path, until: float) -> tuple[Page | None, list[str]]:
    composed, why = _built(record, night, plates, photograph, marks, each, work)
    if why:
        return None, [why]
    if (seconds := until - time.monotonic()) <= 0:
        return None, ["no time left"]
    seen = look(work, str(night.date), photograph, seconds)
    facts = composed.facts.get(str(night.date))
    with Image.open(photograph) as image:
        found = [str(fault) for fault in faults(work / "seen", facts if facts and facts.keep != UNSEEN.keep else None, image.size, work / "site")]
    if found:
        return None, found
    return Page(each.name, composition(seen["wide"]["marks"]) or each.name, picture(work / "seen")), []


def folder_of(work: Path, name: str) -> Path:
    """Where pages() leaves this page, with its site and what the browser saw of it."""
    return work / re.sub(r"\W+", "-", name)


def pages(record: Mapping[str, Any], plates: Path, photograph: bytes, marks: Mapping[str, Any], work: Path,
          offered: Sequence[str] | None = OFFERED, seconds: float = 480) -> tuple[list[Page], dict[str, list[str]]]:
    """The pages that passed, and for every other one why it did not. offered None builds every page that the night allows. A page that is not
    measured when the seconds are over is left out. work is a folder that is not there yet."""
    until = time.monotonic() + seconds
    work.mkdir(parents=True)
    night = next(iter(accepted_nights([record], plates)[0].values()), None)
    if night is None:
        raise ValueError("the record or its plates are not right")
    seen, file = work / "photograph.jpg", work / "marks.json"
    seen.write_bytes(photograph)
    file.write_text(json.dumps(dict(marks)), "utf-8")
    facts, dress = marks_of(file, str(night.date), photograph)
    found = [each for each in candidates(night, photograph, facts, work / "drawings", True, dress)
             if (offered is None or each.name in offered) and (not dress or each.name.removeprefix("space: ") in SCENES)]   # only a scene wears a dress

    def one(each: Candidate) -> tuple[Page | None, list[str]]:
        try:
            return _one(record, night, plates, seen, file, each, folder_of(work, each.name), until)
        except Exception as fault:   # one page that fails must not cost the others
            return None, [f"{type(fault).__name__}: {str(fault)[:200]}"]

    with ThreadPoolExecutor(AT_ONCE) as hands:
        ended = dict(zip([each.name for each in found], hands.map(one, found)))
    return [page for page, _ in ended.values() if page], {name: why for name, (page, why) in ended.items() if not page}


def main(words: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for name in ("record", "plates", "photograph", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--marks", type=Path)
    parser.add_argument("--every", action="store_true", help="also the pages that wait for the owner's yes")
    given = parser.parse_args(words)
    if not os.environ.get("CHROME"):
        parser.error("no Chrome at CHROME")
    marks = json.loads(given.marks.read_text("utf-8")) if given.marks else {"moves": {"kind": "none"}}
    good, bad = pages(json.loads(given.record.read_text("utf-8")), given.plates, given.photograph.read_bytes(), marks, given.out / "work", None if given.every else OFFERED)
    for page in good:
        (given.out / f"{re.sub(r'[^a-z]+', '-', page.name)}.jpg").write_bytes(page.picture)
    (given.out / "pages.json").write_text(json.dumps({"passed": {page.name: page.composition for page in good}, "refused": bad}, indent=1), "utf-8")
    for name, why in bad.items():
        print(f"refused {name}: {'; '.join(why)}", file=sys.stderr)
    print(f"passed: {', '.join(page.name for page in good) or 'none'}")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
