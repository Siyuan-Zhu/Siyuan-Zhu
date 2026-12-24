"""Spoils finished pages on purpose and asks measure.mjs and measure.py, in a real browser, to find each fault, and nothing on the same pages unspoiled.

    CHROME=... python -m tests.test_measure_browser.check FOLDER

Drawn nights and drawn photographs only. Nothing leaves 127.0.0.1.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image

from src.site_publish.measure import faults
from src.sound.listen_page import build_site
from src.sound.moves import Move, lift
from src.sound.scene import SCENES, read_dress
from src.sound.tab_icon import Icon, icons
from tests.listen_records import night
from tests.test_moves_browser.make_site import DRESS, FACTS, PARTS, SIZE, encoded, photograph

DAY = "2030-02-03"
LIT = replace(FACTS, moves=Move("light", PARTS["lamp"]), lift=lift(encoded(photograph())))


def host(kind: str, *files: str):
    """Hands these files out as another host might: packed as WebP under the same name, broken off, or not at all."""
    def spoil(site: Path) -> None:
        for path in [path for name in files for path in (site / DAY).glob(name)]:
            if kind == "packed":
                with Image.open(path) as picture:
                    picture.load()
                    picture.save(path, "WEBP", quality=60)
            elif kind == "broken":
                path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
            else:
                path.unlink()
    return spoil


# What is wrong, on which layout ("lit" is the whole photograph with a light that follows the piece), in which windows, and the word that the report has to use.
# A rule goes to the end of the night's own style; a function gets the folder of the site.
SPOILED = (
    ("the sentence is as pale as the page", "whole", ".phrase{color:color-mix(in srgb,var(--ink) 22%,var(--bg))!important}", ("phone", "wide"), "readable"),
    ("the word has the page's own colour", "aside", ".word{color:var(--bg)!important}", ("phone", "wide"), "readable"),
    ("the sentence runs over a patch of its own colour", "whole", ".phrase{background:linear-gradient(90deg,var(--ink) 75%,transparent 75%)!important}", ("phone", "wide"), "readable"),
    ("the sentence is gone on a device set to dark", "aside", "@media(prefers-color-scheme:dark){.phrase{color:var(--bg)!important}}", ("phone-dark", "wide-dark"), "readable"),
    ("the credits fade", "aside", "footer{opacity:.4!important}", ("phone", "wide"), "readable"),
    ("the word lies on the lamp", "whole", "@media(min-width:700px){.word{position:fixed!important;left:60vw;top:14vh;z-index:9}}", ("wide",), "part 1"),
    ("the sentence lies on the word", "across", ".phrase{position:relative!important;top:-7vw!important;z-index:3}", ("wide",), "lies on"),
    ("the credits lie on the bar", "aside", "footer{position:absolute!important;left:4vw;right:auto;top:75.5vh;bottom:auto!important}", ("wide",), "lies on"),
    ("the word breaks in two", "aside", ".word{white-space:normal!important;overflow-wrap:anywhere!important;width:3ch!important}", ("phone", "wide"), "two lines"),
    ("the word leaves the window", "across", ".word{position:relative!important;left:-9vw!important}", ("phone", "wide"), "leaves its place"),
    ("a box cuts the sentence", "whole", ".phrase{height:.3em!important;overflow:hidden!important}", ("phone", "wide"), "leaves its place"),
    ("the page scrolls sideways", "whole", "html,body{overflow:visible!important}footer{width:130vw!important;max-width:none!important}", ("phone", "wide"), "wide in a window"),
    ("the bar is gone", "aside", ".sound{display:none!important}", ("phone", "wide"), "no bar"),
    ("the play button is tiny", "whole", ".mark{width:14px!important;height:14px!important;min-width:0!important;min-height:0!important;padding:0!important}", ("phone", "wide"), "play button"),
    ("the title of the piece is cut short", "aside", ".title{max-width:3em!important;overflow:hidden!important;text-overflow:ellipsis!important;white-space:nowrap!important}", ("phone", "wide"), "shortened"),
    ("the crop loses the lamp", "whole", "figure{overflow:hidden!important}figure img{object-fit:cover!important;width:300%!important;max-width:none!important;object-position:0 50%!important}", ("phone", "wide"), "is cut"),
    ("something never stops moving in", "whole", "@keyframes on{to{opacity:.99}}.word{animation:on 60s linear!important}", ("phone", "wide"), "come to rest"),
    ("the sentence sits right under the word", "whole", ".phrase{margin-top:-.12em!important}", ("tablet", "wide"), "between the word and the sentence"),
    ("the window's edge cuts the bar", "whole", "@media(min-width:1400px){.sound{position:absolute!important;margin:0!important;top:calc(100svh - 36px)!important}}", ("wide",), "first screen"),
    ("a spot of the word stays after a press", "corner", "[data-alone] main::after{content:'';position:absolute;left:40px;top:60vh;width:5px;height:5px;background:#fff}", ("phone", "tablet-flat"), "left after a press"),
    ("a press leaves the word", "corner", "[data-alone] .word{opacity:1!important}", ("phone", "wide"), "does not take the word away"),
    ("the lamps never change", "corner", "figure::before,.alone::after{opacity:0!important}", ("phone", "wide"), "cannot be seen"),
    ("the named light never comes", "lit", ".glow::before,.glow::after{opacity:0!important}", ("phone", "wide"), "cannot be seen"),
    ("the light burns the photograph out", "lit", "[data-state=plays] .glow::after{opacity:1!important;background:#fff!important;mix-blend-mode:normal!important}", ("phone", "wide"), "turns white"),
    ("the light darkens the photograph", "lit", "[data-state=plays] .glow::after{opacity:.5!important;background:#000!important;mix-blend-mode:normal!important}", ("phone", "wide"), "goes darker"),
    ("a veil comes over the page", "lit", "[data-state=plays] body{background:#777!important}", ("phone", "wide"), "beside the photograph changes"),
    ("less motion is not kept", "lit", "@media(prefers-reduced-motion:reduce){[data-state=plays] figure::after{content:'';position:absolute;inset:0;background:#fff4}}", ("wide",), "less motion"),
    ("something clear lies on the play button", "whole", "main::before{content:'';position:fixed;inset:0;z-index:99}", ("phone", "wide"), "lies on the play button"),
    ("the dot leaves its line", "corner", ".track .dot{margin-top:0!important}", ("phone", "wide"), "off its line"),
    ("a file of the night is not there", "whole", host("gone", "plate-dark*.webp"), ("page",), "not there"),
    ("the icon arrives broken", "whole", host("broken", "tab-64*.png"), ("page",), "icon of 64 pixels"),
)
# Nothing is wrong with these.
SOUND = (("whole", ""), ("aside", ""), ("across", ""), ("corner", ""), ("lit", ""), ("whole", host("packed", "tab-*.png")))


def page(folder: Path, layout: str, spoil="") -> Path:
    """One drawn night in this layout, spoiled by a rule at the end of its own style or by a function."""
    space, facts, picture = ("whole", LIT, photograph()) if layout == "lit" else (layout, FACTS, photograph())
    record, plates = night("S1_BLEED", DAY), folder / "plates"
    if space in SCENES:
        record["photo_height"] = record["photo_width"] * SIZE[1] / SIZE[0]
    plates.mkdir(parents=True)
    for name, ending, tone in (("light", "", 236), ("dark", "-dark", 24)):   # the plate that a browser without the photograph shows
        stream = io.BytesIO()
        Image.new("RGB", (1200, 960), (tone, tone, tone)).save(stream, "WEBP")
        (plates / f"{DAY}{ending}.webp").write_bytes(stream.getvalue())
        record["plates"][name] = hashlib.sha256(stream.getvalue()).hexdigest()
    report = build_site([record], plates, folder / "site", spaces={DAY: space}, facts={DAY: facts}, dresses={DAY: read_dress(DRESS)} if space in SCENES else {},
                        icons={DAY: icons(encoded(picture), Icon("color", PARTS["lamp"]), facts, (DRESS["bg"], DRESS["ink"]))})
    assert not report.left_out and report.pictures[DAY]["space"] == space, (report.left_out, report.pictures)
    picture.save(folder / "photograph.jpg", quality=90)
    if callable(spoil):
        spoil(folder / "site")
    elif spoil:
        style = next((folder / "site" / DAY).glob("night*.css"))
        style.write_text(style.read_text("utf-8") + "\n" + spoil, "utf-8")
    return folder


def seen(folder: Path, layout: str) -> list[str]:
    script = Path(__file__).parents[2] / "src/site_publish/measure.mjs"
    done = subprocess.run(["node", str(script), str(folder / "site"), DAY, str(folder / "photograph.jpg"), str(folder / "seen")], capture_output=True, text=True, timeout=300)
    return [str(fault) for fault in faults(folder / "seen", LIT if layout == "lit" else FACTS, site=folder / "site")] if done.returncode == 0 else [f"measuring failed: {done.stderr[:200]}"]


def main(folder: Path) -> int:
    shutil.rmtree(folder, ignore_errors=True)
    wanted = [(f"good-{number}", layout, spoil) for number, (layout, spoil) in enumerate(SOUND)] + [(f"bad-{number}", layout, spoil) for number, (_, layout, spoil, *_) in enumerate(SPOILED)]
    with ThreadPoolExecutor(2) as hands:   # each opens four windows at once
        found = list(hands.map(lambda one: seen(page(folder / one[0], *one[1:]), one[1]), wanted))
    failed = 0
    for (layout, spoil), report in zip(SOUND, found):
        failed += bool(report)
        print("FAIL" if report else "ok  ", f"{layout}{', its icons packed again by the host' if spoil else ''}: nothing is wrong", report or "")
    for (what, _, _, sizes, says), report in zip(SPOILED, found[len(SOUND):]):
        missed = [size for size in sizes if not any(line.startswith(size + ":") and says in line for line in report)]
        failed += bool(missed)
        print("FAIL" if missed else "ok  ", f"{what}: found", f"not on {', '.join(missed)}: {report}" if missed else "")
    return failed


if __name__ == "__main__":
    if not os.environ.get("CHROME"):
        print("SKIP: no CHROME")
        sys.exit(0)
    sys.exit(1 if main(Path(sys.argv[1])) else 0)
