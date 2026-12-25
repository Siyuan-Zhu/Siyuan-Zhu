"""Spoils one line in each part of the composed page's style and asks check.mjs, in a real browser, to find it.

    python -m tests.test_composed_browser.make_site FOLDER
    CHROME=... python -m tests.test_composed_browser.planted FOLDER

Only files under FOLDER are changed. Nothing leaves 127.0.0.1.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys

CHECK = Path(__file__).with_name("check.mjs")
# The file of the style that holds the line, what is wrong afterwards, the line's words, what stands there instead, and what the check has to say.
FAULTS = (
    ("composed-look.css", "a word on the ground keeps the color that it has on the photograph", "0);color:var(--now)", "0);color:var(--word)", "the word has the color that reads on the ground"),
    ("composed-where.css", "on a phone light from the right comes from above", '[data-falls="right"]{--falls:90deg}', '[data-falls="right"]{--falls:0deg}', "the light in the letters comes from its side"),
    ("composed-where.css", "a small square window forgets that it's an upright one too", "var(--strip,clamp(300px,38svh,330px))", "var(--strip,150px)", "has the strip of an upright one"),
    ("composed-picture.css", "a drawing runs out over a strip as slowly as a photograph", "--runs-out:.15", "--runs-out:.28", "it runs out into the ground instead of ending in a line"),
    ("composed-picture.css", "the calm behind a sentence is as wide as its column", "max-width:max-content", "max-width:none", "the calm behind the sentence is no wider than its words"),
    ("composed-when.css", "the word stays when the picture is pressed", "[data-alone] .word{opacity:0}", "", "a press takes the word away"),
    ("composed-when.css", "the light has forgotten its side", "--way:var(--falls,90deg)", "--way:90deg", "the light in the letters comes from its side"),
    ("composed-where.css", "a hand opens the page under bar and credits too, since the ground is kept in the wrong corner", "--corner:calc(100vw - var(--X))", "--corner:0px", "bar and credits keep the ground under them"),
    ("composed-where.css", "a page that a hand opens hides no more than any other until then", "--more:var(--hides,0)", "--more:0", "the ground draws back so far that a hand can see it"),
    ("composed-print.css", "on paper the photograph still runs out into a ground that isn't there", "height:auto;-webkit-mask-image:none;mask-image:none}", "height:auto}", "the picture stands whole over the words"),
)


def found(folder: Path, number: int) -> bool:
    """Whether the check stops at this fault, and says so in its own words."""
    file, what, line, instead, said = FAULTS[number]
    spoiled = folder.with_name(f"{folder.name}-spoiled-{number}")
    shutil.rmtree(spoiled, ignore_errors=True)
    shutil.copytree(folder, spoiled)
    for style in (spoiled / "site").rglob("composed.*.css"):
        text = style.read_text("utf-8")
        if text.count(line) != 1:
            raise SystemExit(f"{file}: the line of this fault stands there {text.count(line)} times: {line}")
        style.write_text(text.replace(line, instead), "utf-8")
    run = subprocess.run(["node", str(CHECK), str(spoiled)], capture_output=True, text=True)
    seen = run.returncode == 1 and any(row.startswith("FAIL") and said in row for row in run.stdout.splitlines())
    print("ok" if seen else "MISSED", f"{file}: {what}", run.stdout.splitlines()[-1:], flush=True)
    return seen


if __name__ == "__main__":
    with ThreadPoolExecutor(2) as hands:
        sys.exit(not all(list(hands.map(lambda number: found(Path(sys.argv[1]), number), range(len(FAULTS))))))
