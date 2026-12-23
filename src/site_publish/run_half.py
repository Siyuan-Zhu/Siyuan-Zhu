"""Make the page's half of one edition from main's code and prove that it belongs to the published plates.

  run_half.py DATE OUT [--address ADDRESS.json]      from the top of a checkout of main

With --address ({"date", "number", "src"} as the private store keeps it) it gets the photograph in the edition's own size, draws
the plates again until one plan gives both of main's checksums byte for byte, and only then makes the half, with text shaping set
as that plan drew. The manifest and the plates are main's; for an older edition they are those that main had on its night. Without --address the run is a rehearsal: the smaller copy of the
photograph on main, an invented address, no checksums. It writes to OUT and nowhere else (no bytecode either).

Exit 0: proven and the half made (or a rehearsal made its half). 1: no plan gives both plates. 2: refused (wrong words, an address
that is not main's photograph, no manifest of DATE's edition on main, OUT there already, or a fault while drawing). 3: make_half did
not make the half. The line "checksums: both plates equal main's" is printed only once the half is made. On any refusal OUT may hold
the photograph; a caller starts the next run in a new OUT.
"""
import sys

sys.dont_write_bytecode = True   # set before the imports of main's code: this run writes to OUT only

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path.cwd()
TOOLS = ROOT / "tools/launch"   # Sound's make_half.py
sys.path[:0] = [str(ROOT), str(TOOLS)]
CUT = [("fit", "crop"), ("crop", "entropy,edges")]  # the cut the listening page's address names (the photograph itself: fetch)
UNSHAPED = ("import os, runpy, sys; sys.argv = sys.argv[1:]; sys.path[:0] = [os.getcwd(), os.path.dirname(sys.argv[0])]; "
            "from src.zeitgeist.plate import edition_look; edition_look.shaping_available = lambda: False; "
            "runpy.run_path(sys.argv[0], run_name='__main__')")   # make_half as a runner without raqm draws


class Refused(Exception):
    """The run stops before drawing; the reason is printed."""


def with_values(src: str, values) -> str:
    parts = urlsplit(src)
    kept = [pair for pair in parse_qsl(parts.query) if pair[0] not in {"w", "h", "fit", "crop", "q", "fm"}]
    return urlunsplit(parts._replace(query=urlencode(kept + values, safe=",")))


def forget_shaped_styles() -> None:
    """The plate code keeps some text styles in caches whose key leaves out shaping; empty them when shaping changes."""
    for name, module in list(sys.modules.items()):
        if name.startswith("src.zeitgeist.plate"):
            for value in list(vars(module).values()):
                if callable(getattr(value, "cache_clear", None)):
                    value.cache_clear()


def published(day: str, entry: dict) -> tuple[dict, dict[str, bytes]]:
    """The manifest and the two plates of day's edition: main's own, or, once a newer edition is on main, those of its history."""
    from src.sound import handover

    def then(commit: str, path: str) -> bytes:
        return subprocess.run(["git", "show", f"{commit}:{path}"], cwd=ROOT, capture_output=True, check=True).stdout
    manifest = json.loads((ROOT / handover.MANIFEST_PATH).read_text("utf-8"))
    if manifest.get("date") == day:
        return manifest, {path: (ROOT / path).read_bytes() for path, _ in handover.PLATES}
    history = subprocess.run(["git", "log", "--format=%H", "--", handover.MANIFEST_PATH], cwd=ROOT, capture_output=True, text=True).stdout
    for commit in history.split():
        older = json.loads(then(commit, handover.MANIFEST_PATH))
        if (older.get("date"), older.get("publication_id")) == (day, entry.get("publication_id")):
            print(f"main's manifest is of {manifest.get('date')}: the plates of {day} come from main's history", flush=True)
            return older, {path: then(commit, path) for path, _ in handover.PLATES}
    raise Refused(f"main's manifest is of another edition ({manifest.get('date')}), and its history has none of {day}")


def same_plates(day: str, photo: Path) -> tuple[str | None, str]:
    """Draw every plan of the edition's code. Returns ("on" or "off", the plan) for the shaping that gave both published plates,
    or (None, "") when no plan does."""
    from PIL import Image
    from make_half import plans
    from src.sound import handover
    from src.zeitgeist.plate import edition_look as look
    from src.zeitgeist.visual_router import encode_plate
    entry = next((entry for entry in json.loads((ROOT / handover.FEED_PATH).read_text("utf-8"))["entries"] if entry["date"] == day), None)
    if entry is None:
        raise Refused(f"main's feed has no edition of {day}")
    manifest, plates = published(day, entry)
    values = handover.feed_values(entry)
    word, gloss, credit = values["word"], values["phrase"], "Photograph by " + values["name"]
    wanted = [manifest["files"][path] for path, _ in handover.PLATES]
    for path, checksum in zip((path for path, _ in handover.PLATES), wanted):
        if hashlib.sha256(plates[path]).hexdigest() != checksum:
            raise Refused(f"main's {path} differs from main's manifest")
        print(f"main {path}: as the manifest says", flush=True)
    hero = Image.open(photo).convert("RGB")
    proven = []

    def attempt() -> bool:
        tried, nearest = set(), 0
        for plan in plans(look, manifest["archetype"], day, hero, word, gloss, credit):
            if str(plan) in tried:
                continue
            tried.add(str(plan))
            pair = look.render_edition_pair(hero, word=word, gloss=gloss, date_iso=day, credit=credit, plan=plan)
            drawn = [hashlib.sha256(encode_plate(plate)).hexdigest() for plate in pair]
            nearest = max(nearest, sum(a == b for a, b in zip(drawn, wanted)))
            if drawn == wanted:
                proven.append(f"{plan.lettering} {plan.voice} {plan.gloss_face} {plan.setting}")
                print(f"proof: both plates equal main's, {proven[-1]}", flush=True)
                return True
        print(f"checksums: none of {len(tried)} plans gives both plates (most equal: {nearest} of 2)", flush=True)
        return False

    shaping = both_ways(look, attempt, forget_shaped_styles)
    return shaping, (proven[-1] if shaping else "")


def both_ways(look, attempt, forget=lambda: None) -> str | None:
    """This runner may shape text (raqm) where the edition's runner did not, and then the plates were drawn without shaping. So when
    no plan matches with shaping, try once more with it off, as that runner draws. Returns the shaping that matched, or None."""
    on = look.shaping_available()
    print(f"raqm available on this runner: {'yes' if on else 'no'}", flush=True)   # the same words as the edition's log
    if attempt():
        return "on" if on else "off"
    if not on:
        return None
    real = look.shaping_available
    look.shaping_available = lambda: False
    forget()
    try:
        print("trying again with shaping off, as a runner without raqm draws", flush=True)
        return "off" if attempt() else None
    finally:
        look.shaping_available = real
        forget()


def fetch(given: Path, day: str, out: Path) -> tuple[Path, str]:
    """The edition's own photograph, from the address the private store keeps, checked against main's feed first."""
    import httpx
    from src.sound import handover
    from src.zeitgeist.visual_router import edition_crop_url
    row = json.loads(given.read_text("utf-8"))
    entry = next((entry for entry in json.loads((ROOT / handover.FEED_PATH).read_text("utf-8"))["entries"] if entry["date"] == day), None)
    if entry is None or row.get("date") != day or entry["image_url"] != f"https://unsplash.com/photos/{row.get('number')}":
        raise Refused("the address is of another photograph than main's feed names")
    address = edition_crop_url(row["src"])   # the edition's own address: imgix renders another one as other pixels
    if urlsplit(address)[:2] != ("https", "images.unsplash.com"):
        raise Refused("not an address of Unsplash")
    photo = out / "photograph.jpg"
    photo.write_bytes(httpx.get(address, timeout=30).raise_for_status().content)
    return photo, with_values(row["src"], CUT)


def make_half(day: str, photo: Path, src: str, out: Path, shaping: str) -> int:
    words = [str(TOOLS / "make_half.py"), day, "--photo", str(photo), "--src", src, "--out", str(out / f"half-{day}.json"),
             "--repo", str(ROOT), "--branch", "HEAD", "--main", "HEAD"]
    words = [sys.executable, "-c", UNSHAPED, *words] if shaping == "off" else [sys.executable, *words]
    return subprocess.run(words, cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}).returncode


def main(day: str, out: Path, given: Path | None = None) -> int:
    if out.exists():
        print("refused: OUT is there already", flush=True)
        return 2
    out.mkdir(parents=True)
    try:
        if given is None:
            print("rehearsal: invented address, small photograph", flush=True)
            return make_half(day, ROOT / f"assets/pulse/{day}.webp", "invented", out, "on")
        photo, src = fetch(given, day, out)
        print("real address, the edition's own size", flush=True)
        shaping, plan = same_plates(day, photo)
    except Refused as why:
        print(f"refused: {why}", flush=True)
        return 2
    except Exception as fault:   # an unreadable file or a failed fetch: a refusal, never a half
        print(f"refused: {type(fault).__name__}", flush=True)
        return 2
    if shaping is None:
        return 1
    if shaping == "off":
        print("the half is made with shaping off, as the plates were drawn", flush=True)
    made = make_half(day, photo, src, out, shaping)
    if made:
        print(f"refused: make_half did not make the half (exit {made})", flush=True)
        return 3
    print(f"checksums: both plates equal main's, {plan}", flush=True)
    return 0


class Words(argparse.ArgumentParser):
    def error(self, message):   # wrong words are a refusal (2), never a rehearsal and never "no plan"
        print(f"refused: {message}", flush=True)
        raise SystemExit(2)


def words(argv: list[str]) -> argparse.Namespace:
    parser = Words(prog="run_half.py", add_help=False, allow_abbrev=False)
    parser.add_argument("date")
    parser.add_argument("out", type=Path)
    parser.add_argument("--address", type=Path)
    return parser.parse_args(argv)


if __name__ == "__main__":
    given = words(sys.argv[1:])
    raise SystemExit(main(given.date, given.out, given.address))
