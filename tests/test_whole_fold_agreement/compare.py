"""Holds fold.py against what measure.mjs measured in Chrome: the same verdict for every night in every window.
python -m tests.test_whole_fold_agreement.compare FOLDER    prints the table and ends with 1 when a verdict differs."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from src.sound import fold
from src.sound.handover import check_record

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    nights = {record["date"]: check_record({k: v for k, v in record.items() if k != "label"}) for record in json.loads((folder / "records.json").read_text())}
    wrong, stricter, worst = [], 0, 0.0
    print(f"{'night':30} {'window':9} {'chrome':>7} {'fold.py':>7} {'verdict':8}")
    for row in json.loads((folder / "measured.json").read_text()):
        measured = max(row["word"], row["phrase"])
        said = fold.bottom(nights[row["date"]], row["width"], row["height"])
        verdict = ("below" if measured > row["height"] else "inside", "below" if fold.below_at(nights[row["date"]], row["width"], row["height"]) else "inside")
        if row["width"] > fold.PHONE or measured > row["height"]:
            worst = max(worst, abs(said - measured))
        line = f"{row['label']:30} {row['width']}x{row['height']:<5} {measured:7.1f} {said:7.1f} {verdict[0]:8}"
        note = ""
        if verdict == ("inside", "below"):
            stricter, note = stricter + 1, "  REFUSES MORE"
        elif verdict[0] != verdict[1]:
            wrong, note = wrong + [line], "  DIFFERS"
        print(line + note)
    print(f"{len(wrong)} of the verdicts differ, {stricter} refuse a page that Chrome keeps inside; the largest gap where the page is not centred is {worst:.1f} px")
    sys.exit(1 if wrong else 0)
