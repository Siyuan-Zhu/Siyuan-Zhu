"""Make the page's half of one past edition on a GitHub runner and prove that it belongs to the published plates.

  run_half.py DATE OUT [--address ADDRESS.json]      from the top of a checkout of main

With --address ({"date", "number", "src"} as the private store keeps it) it gets the photograph in the edition's
own size, makes the half and draws the plates again; both must have the checksums that main's manifest names. Without it the run is a
rehearsal: the smaller copy of the photograph on main, an invented address, no checksums. It writes to OUT and nowhere else.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path.cwd()
HERE = ROOT / "tools/launch"   # Sound's make_half.py
sys.path[:0] = [str(ROOT), str(HERE)]
CUT = [("fit", "crop"), ("crop", "entropy,edges")]  # as src/zeitgeist/visual_router.py asks for the photograph
SIZE = [("w", "2400"), ("h", "1600"), *CUT, ("q", "90"), ("fm", "jpg")]


def with_values(src: str, values) -> str:
    parts = urlsplit(src)
    kept = [pair for pair in parse_qsl(parts.query) if pair[0] not in {"w", "h", "fit", "crop", "q", "fm"}]
    return urlunsplit(parts._replace(query=urlencode(kept + values, safe=",")))


def same_plates(day: str, photo: Path) -> bool:
    """Draw every plan of the edition's code; say whether one gives both published plates byte for byte."""
    from PIL import Image
    from make_half import plans
    from src.sound import handover
    from src.zeitgeist.plate import edition_look as look
    from src.zeitgeist.visual_router import encode_plate
    manifest = json.loads((ROOT / handover.MANIFEST_PATH).read_text("utf-8"))
    entry = next(entry for entry in json.loads((ROOT / handover.FEED_PATH).read_text("utf-8"))["entries"] if entry["date"] == day)
    values = handover.feed_values(entry)
    word, gloss, credit = values["word"], values["phrase"], "Photograph by " + values["name"]
    wanted = [manifest["files"][path] for path, _ in handover.PLATES]
    for path, checksum in zip((path for path, _ in handover.PLATES), wanted):
        print(f"main {path}: {'as the manifest says' if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == checksum else 'DIFFERS FROM THE MANIFEST'}")
    hero = Image.open(photo).convert("RGB")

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
                print(f"checksums: both plates equal main's, {plan.lettering} {plan.voice} {plan.gloss_face} {plan.setting}")
                return True
        print(f"checksums: none of {len(tried)} plans gives both plates (most equal: {nearest} of 2)")
        return False

    return both_ways(look, attempt)


def both_ways(look, attempt) -> bool:
    """This runner has the shaping libraries (raqm) for Sound's drawing; the edition's runner may not, and then it drew
    the plates without shaping. So when no plan matches with shaping, try once more with it off, as that runner draws."""
    on = look.shaping_available()
    print(f"raqm available on this runner: {'yes' if on else 'no'}", flush=True)   # the same words as the edition's log
    if attempt():
        return True
    if not on:
        return False
    real = look.shaping_available
    look.shaping_available = lambda: False
    try:
        print("trying again with shaping off, as a runner without raqm draws", flush=True)
        return attempt()
    finally:
        look.shaping_available = real


def main(day: str, out: Path, given: Path | None = None) -> int:
    out.mkdir()
    photo, src = ROOT / f"assets/pulse/{day}.webp", "invented"
    if given is not None:
        import httpx
        row = json.loads(given.read_text("utf-8"))
        entry = next(entry for entry in json.loads((ROOT / "data/pulse_feed.json").read_text("utf-8"))["entries"] if entry["date"] == day)
        if row["date"] != day or entry["image_url"] != f"https://unsplash.com/photos/{row['number']}":
            print("refused: the address is of another photograph than main's feed names")
            return 2
        address = with_values(row["src"], SIZE)
        if urlsplit(address)[:2] != ("https", "images.unsplash.com"):
            print("refused: not an address of Unsplash")
            return 2
        photo, src = out / "photograph.jpg", with_values(row["src"], CUT)
        photo.write_bytes(httpx.get(address, timeout=30).raise_for_status().content)
    print("rehearsal: invented address, small photograph" if src == "invented" else "real address, the edition's own size", flush=True)
    made = subprocess.run([sys.executable, HERE / "make_half.py", day, "--photo", photo, "--src", src, "--out", out / f"half-{day}.json",
                           "--repo", ROOT, "--branch", "HEAD", "--main", "HEAD"]).returncode
    equal = same_plates(day, photo)
    return made or (src != "invented" and not equal)


if __name__ == "__main__":
    args = sys.argv[1:]
    address = Path(args[args.index("--address") + 1]) if "--address" in args else None
    raise SystemExit(main(args[0], Path(args[1]), address))
