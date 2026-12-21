"""Builds the site of the drawn tests for check.mjs and names its heaviest night. With --block it also puts a 2 MB stylesheet in front of
the fonts of every page, so that the check can be seen to fail. python -m tests.test_slow_line_browser.make_site FOLDER [--block]"""
from __future__ import annotations

import json
import gzip
import os
import re
import runpy
import sys
from pathlib import Path

BLOCK, LIMIT, PAD = 2_000_000, 600_000, "pad"


def inject(html: str, tag: str) -> str:
    """The tag as the first thing after the charset, where the page has no head tag."""
    return html.replace('<meta charset="utf-8">', '<meta charset="utf-8">' + tag, 1)


def as_sent(site: Path, page: Path) -> int:
    """What a first visit to the page loads from us as the browser receives it, without the photograph and the music: text packed, the rest as it is."""
    size = 0
    html = page.read_text("utf-8")
    for address in {page.relative_to(site).as_posix(), *re.findall(r'(?:href|src)="(/[^"#]+)"', html)}:
        path = site / address.strip("/")
        if path.is_file() and path.suffix not in (".webp", ".jpg", ".wav"):
            data = path.read_bytes()
            size += len(gzip.compress(data, 9, mtime=0)) if path.suffix in (".html", ".css", ".js", ".svg") else len(data)
    return size


def pad(site: Path, night: str) -> int:
    """A copy of the night with incompressible bytes in a font that its head preloads first, up to LIMIT as sent. Gives what it weighs."""
    page = (site / night / "index.html").read_text("utf-8")
    (site / PAD).mkdir()
    (site / PAD / "index.html").write_text(inject(page, '<link rel="preload" as="font" type="font/woff2" crossorigin href="/a/pad.woff2">'), "utf-8")
    (site / "a" / "pad.woff2").write_bytes(b"")
    base = as_sent(site, site / PAD / "index.html")
    if base > LIMIT:
        raise SystemExit(f"the page already weighs {base} bytes as sent, over {LIMIT}")
    (site / "a" / "pad.woff2").write_bytes(os.urandom(LIMIT - base))
    return as_sent(site, site / PAD / "index.html")


def block(site: Path) -> None:
    """A stylesheet that every page must load before it paints, ahead of everything else in the head."""
    (site / "a").mkdir(exist_ok=True)
    (site / "a" / "slow.css").write_bytes(b"/*" + os.urandom(BLOCK * 3 // 4).hex().encode()[:BLOCK] + b"*/")
    for page in [site / "index.html", *site.glob("*/index.html")]:
        text = page.read_text("utf-8")
        page.write_text(inject(text, '<link rel="stylesheet" href="/a/slow.css">'), "utf-8")


if __name__ == "__main__":
    folder, blocked = Path(sys.argv[1]), "--block" in sys.argv[2:]
    sys.argv = ["make_site", str(folder)]
    built = runpy.run_module("tests.test_drawn_browser.make_site", run_name="__main__")
    # The front page is the newest night, so the heaviest night is picked from the others.
    weights = {day: note["bytes"] for day, note in built["report"].pictures.items()}
    night = max(weights, key=weights.get)
    (folder / "heavy.json").write_text(json.dumps({"night": night, "bytes": weights[night], "padded": PAD, "as_sent": pad(folder / "site", night)}))
    if blocked:
        block(folder / "site")
