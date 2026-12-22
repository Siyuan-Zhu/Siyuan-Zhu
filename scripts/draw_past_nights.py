#!/usr/bin/env python3
"""Draw the plates of past nights again and print a checksum of each, so that two machines can be compared line by line.

  draw_past_nights.py NIGHTS      the last NIGHTS editions of the feed

Uses what is public on main: the feed's words and the smaller copy of each photograph. For every template and voice it draws the first plan that the
edition's own code offers, in light and dark. So the checksums are not those of the published plates, which were drawn from the full photograph; they
show whether a machine's fonts, letter shaping and image library draw as another's. No network, no store.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools/launch")]


def lines(nights: int, root: Path = ROOT):
    from PIL import Image
    from make_half import plans
    from src.sound import handover
    from src.zeitgeist.plate import edition_look as look
    from src.zeitgeist.visual_router import encode_plate
    yield f"letter shaping: {'yes' if look.shaping_available() else 'no'}"
    entries = json.loads((root / handover.FEED_PATH).read_text("utf-8"))["entries"]
    kept = [entry for entry in entries if (root / f"assets/pulse/{entry['date']}.webp").is_file()]
    for entry in sorted(kept, key=lambda entry: entry["date"])[-nights:]:
        day, values = entry["date"], handover.feed_values(entry)
        photo = Image.open(root / f"assets/pulse/{day}.webp").convert("RGB")
        words = (values["word"], values["phrase"], "Photograph by " + values["name"])
        for template in look.TEMPLATES:
            seen = set()
            for plan in plans(look, template, day, photo, *words):
                if plan.voice in seen:
                    continue
                seen.add(plan.voice)
                pair = look.render_edition_pair(photo, word=words[0], gloss=words[1], date_iso=day, credit=words[2], plan=plan)
                yield f"{day} {template} {plan.voice} " + " ".join(hashlib.sha256(encode_plate(plate)).hexdigest()[:16] for plate in pair)


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not argv[0].isdigit() or not int(argv[0]):
        print("usage: draw_past_nights.py NIGHTS")
        return 2
    for line in lines(int(argv[0])):
        print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
